#!/usr/bin/env python3
"""
Rolimons Upgrade Finder
Scans user inventory and finds 3-4 item combinations to upgrade into a single target item
based on value and overpay percentage.
"""

import argparse
import json
import sys
import time
import re
from itertools import combinations
from collections import Counter
from bisect import bisect_left, bisect_right
import os
import traceback
from typing import Dict, List, Optional, Set, Tuple, Union

try:
    import requests
except ImportError:
    print("Error: 'requests' library not found. Install with: pip install requests")
    sys.exit(1)

try:
    from tqdm import tqdm
except ImportError:
    tqdm = None
    print("Note: 'tqdm' not installed. Progress bars disabled. Install with: pip install tqdm")

# API Configuration
ROLIMONS_API_URL = "https://api.rolimons.com/items/v2/itemdetails"
ROBLOX_INVENTORY_URL = "https://inventory.roblox.com/v1/users/{user_id}/assets/collectibles?limit=100&sortOrder=Desc"
REQUEST_TIMEOUT = 30
MAX_RETRIES = 3
RETRY_DELAY = 2

# Data indices
IDX_NAME = 0
IDX_ACRONYM = 1
IDX_RAP = 2
IDX_VALUE = 3
IDX_DEMAND = 5

class RolimonsUpgradeFinder:
    def __init__(self, config: dict):
        self.config = config
        self.user_id = config.get("user_id")
        self.upgrade_targets = config.get("upgrade_targets", {})
        self.blacklisted_ids = set(config.get("blacklisted_ids", []))
        self.blacklisted_uaids = set(config.get("blacklisted_uaids", []))
        self.whitelisted_uaids = set(config.get("whitelisted_uaids", []))
        self.whitelisted_ids = set(config.get("whitelisted_ids", []))
        self.include_unassigned = config.get("include_unassigned_demand", False)
        self.prioritize_rap = config.get("prioritize_rap_over_demand", False)
        self.max_item_percentage = config.get("max_item_percentage", 100) / 100.0
        self.superset_prevention = config.get("superset_prevention", True)
        self.robux = config.get("robux", 0)
        self.robux_group_amount = config.get("robux_group_amount", 100)
        self.max_robux_groups = self.robux // self.robux_group_amount if self.robux_group_amount > 0 else 0
        self.verbose = True
        
        self.rolimons_items = {} # id -> data
        self.sorted_rolimons_values = [] # list of (value, item_data) for binary search
        self.sorted_values_only = [] # list of just values for bisect
        self.user_inventory = [] # list of item_ids (flattened)
        self.best_upgrades = {} # target_id -> best_combo_dict
        self.valid_subsets = {} # target_id -> list of frozensets (for superset prevention)

    def log(self, msg: str):
        if self.verbose:
            print(msg)

    def fetch_rolimons_data(self) -> bool:
        self.log("Fetching Rolimons data...")
        try:
            resp = requests.get(ROLIMONS_API_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
            if not data.get("success"):
                return False
            
            count = 0
            items_list = []
            for item_id_str, item_data in data["items"].items():
                item_id = int(item_id_str)
                value = item_data[IDX_VALUE]
                rap = item_data[IDX_RAP]
                
                # Use RAP if Value is unassigned (-1)
                effective_value = value if value != -1 else rap
                
                if effective_value is None or effective_value <= 0:
                    continue
                
                item_obj = {
                    "id": item_id,
                    "name": item_data[IDX_NAME],
                    "acronym": item_data[IDX_ACRONYM],
                    "value": effective_value,
                    "rap": rap,
                    "demand": item_data[IDX_DEMAND]
                }
                self.rolimons_items[item_id] = item_obj
                items_list.append(item_obj)
                count += 1
                
            # Sort for binary search
            self.sorted_rolimons_values = sorted(items_list, key=lambda x: x["value"])
            self.sorted_values_only = [x["value"] for x in self.sorted_rolimons_values]
            self.log(f"Loaded {count} items with values from Rolimons.")
            return True
        except Exception as e:
            self.log(f"Error fetching Rolimons data: {e}")
            return False

    def get_user_collectibles(self) -> bool:
        if not self.user_id:
            self.log("Error: No user_id specified in config.")
            return False
            
        url = ROBLOX_INVENTORY_URL.format(user_id=self.user_id)
        self.log(f"Fetching inventory for User ID {self.user_id}...")
        
        # Track total and on-hold counts per assetId so we only remove
        # the held copies, not the entire stack.
        asset_total_counts = {}   # assetId -> total count
        asset_hold_counts = {}    # assetId -> on-hold count
        cursor = ""
        
        while True:
            fetch_url = url + (f"&cursor={cursor}" if cursor else "")
            try:
                resp = requests.get(fetch_url, timeout=REQUEST_TIMEOUT)
                if resp.status_code == 429:
                    self.log("Rate limited, waiting...")
                    time.sleep(5)
                    continue
                resp.raise_for_status()
                data = resp.json()
                
                for asset in data.get("data", []):
                    asset_id = asset.get("assetId")
                    uaid = asset.get("userAssetId")
                    
                    # Check if tracked by Rolimons (has value)
                    if asset_id not in self.rolimons_items:
                        continue
                    
                    # Skip blacklisted UAIDs
                    if uaid and uaid in self.blacklisted_uaids:
                        continue
                    
                    # Count total and held copies separately
                    asset_total_counts[asset_id] = asset_total_counts.get(asset_id, 0) + 1
                    if asset.get("isOnHold"):
                        if uaid and uaid in self.whitelisted_uaids:
                            self.log(f"  Item {asset_id} (UAID: {uaid}) is on hold but whitelisted. Ignoring hold.")
                        else:
                            asset_hold_counts[asset_id] = asset_hold_counts.get(asset_id, 0) + 1
                    
                cursor = data.get("nextPageCursor")
                if not cursor:
                    break
            except Exception as e:
                self.log(f"Error fetching inventory: {e}")
                return False
        
        # Build inventory: for each assetId, include (total - held) copies
        items_found = []
        for asset_id, total in asset_total_counts.items():
            held = asset_hold_counts.get(asset_id, 0)
            usable = total - held
            if held > 0:
                self.log(f"  Item {asset_id} ({self.rolimons_items[asset_id]['name']}): {total} total, {held} on hold, using {usable}")
            for _ in range(usable):
                items_found.append(asset_id)
        
        self.user_inventory = sorted(items_found)
        self.log(f"Found {len(self.user_inventory)} eligible items in inventory.")
        return True

    def parse_percentage_range(self, range_str: str) -> Tuple[float, float]:
        # Returns (min_pct, max_pct) as decimals, e.g. 5-7% -> (0.05, 0.07)
        try:
            parts = [s.strip().replace('%', '') for s in range_str.split('-')]
            if len(parts) == 1:
                val = float(parts[0]) / 100.0
                return (val, val)
            elif len(parts) == 2:
                # Handle 7-5% (reverse inputs) just in case
                v1, v2 = float(parts[0])/100.0, float(parts[1])/100.0
                return (min(v1, v2), max(v1, v2))
        except:
            pass
        return (0.0, 0.0)

    def find_upgrades(self):
        # 3 items and 4 items
        for count in [3, 4]:
            key = f"{count}_items"
            target_str = self.upgrade_targets.get(key)
            if not target_str:
                continue
                
            min_overpay, max_overpay = self.parse_percentage_range(str(target_str))
            self.log(f"\nProcessing {count}-item upgrades (Overpay: {min_overpay*100:.1f}% - {max_overpay*100:.1f}%)...")
            if self.max_robux_groups > 0:
                self.log(f"Robux Feature ENABLED: Up to {self.max_robux_groups} groups of {self.robux_group_amount} R$ will be used to hit the middle overpay.")
            
            unique_combos = set()
            
            if len(self.user_inventory) < count:
                continue

            inv_combos = combinations(self.user_inventory, count)
            
            if tqdm:
                inv_combos = tqdm(inv_combos, desc=f"Scanning {count}-item combos", disable=not self.verbose)

            combo_matches = 0
            
            for combo in inv_combos:
                combo_ids = tuple(sorted(combo))
                if combo_ids in unique_combos:
                    continue
                unique_combos.add(combo_ids)
                
                # Calculate Total Value
                total_value = sum(self.rolimons_items[i]["value"] for i in combo_ids)
                
                # Apply Max Item Percentage Filter
                if self.max_item_percentage < 1.0:
                    max_allowed_val = total_value * self.max_item_percentage
                    if any(self.rolimons_items[i]["value"] > max_allowed_val for i in combo_ids):
                        continue
                
                max_robux = self.max_robux_groups * self.robux_group_amount
                target_val_min = total_value / (1.0 + max_overpay)
                target_val_max = (total_value + max_robux) / (1.0 + min_overpay)
                
                # Find valid targets in Rolimons DB
                potential_targets = self.find_items_in_value_range(target_val_min, target_val_max)
                
                for target in potential_targets:
                    target_id = target["id"]
                    
                    # Superset Prevention Check
                    if count == 4 and self.superset_prevention:
                        if target_id in self.valid_subsets:
                            current_set = frozenset(combo_ids)
                            if any(subset.issubset(current_set) for subset in self.valid_subsets[target_id]):
                                continue

                    # Check demand of target
                    if not self.include_unassigned and target["demand"] == -1:
                        continue

                    # Apply Whitelist/Blacklist to TARGET
                    if self.whitelisted_ids:
                        if target["id"] not in self.whitelisted_ids:
                            continue
                    elif target["id"] in self.blacklisted_ids:
                        continue
                        
                    # Calculate robux to add
                    mid_overpay = (min_overpay + max_overpay) / 2.0
                    robux_needed = target["value"] * (1.0 + mid_overpay) - total_value
                    
                    groups_used = 0
                    if robux_needed > 0 and self.robux_group_amount > 0:
                        groups_to_add = int(robux_needed // self.robux_group_amount)
                        groups_used = min(groups_to_add, self.max_robux_groups)
                    
                    robux_added = groups_used * self.robux_group_amount
                    actual_overpay = ((total_value + robux_added) / target["value"]) - 1.0
                    
                    # Verify overpay is still within bounds
                    if actual_overpay < min_overpay - 1e-6 or actual_overpay > max_overpay + 1e-6:
                        continue
                        
                    avg_demand = sum(self.rolimons_items[i]["demand"] for i in combo_ids) / len(combo_ids)
                    
                    # Logic Correction: I need RAP in self.rolimons_items to calculate total RAP.
                    # I'll patch fetches in a second to include RAP. Assuming I have it:
                    give_rap_sum = sum(self.rolimons_items[i].get("rap", 0) for i in combo_ids) 
                    
                    new_entry = {
                        "give_ids": list(combo_ids),
                        "get_id": target["id"],
                        "give_value": total_value + robux_added,
                        "get_value": target["value"],
                        "overpay_pct": actual_overpay,
                        "avg_demand": avg_demand,
                        "give_rap": give_rap_sum,
                        "target_demand": target["demand"],
                        "robux_added": robux_added
                    }
                    
                    # Deduplication Logic
                    target_id = target["id"]
                    
                    # Track valid subset for 4-item superset prevention
                    if count == 3 and self.superset_prevention:
                        if target_id not in self.valid_subsets:
                            self.valid_subsets[target_id] = []
                        self.valid_subsets[target_id].append(frozenset(combo_ids))

                    if target_id not in self.best_upgrades:
                        self.best_upgrades[target_id] = new_entry
                        combo_matches += 1
                    else:
                        existing = self.best_upgrades[target_id]
                        # Tie-breakers:
                        # 0. Item Count (Higher is BETTER)
                        # 1. Lower OP% is better
                        # 2. Lower Avg Give Demand is better
                        # 3. Lower Total Give RAP is better
                        
                        is_better = False
                        new_count = len(new_entry["give_ids"])
                        old_count = len(existing["give_ids"])
                        
                        if new_count > old_count:
                            is_better = True
                        elif new_count == old_count:
                            if actual_overpay < existing["overpay_pct"] - 0.0001: # epsilon
                                is_better = True
                            elif abs(actual_overpay - existing["overpay_pct"]) < 0.0001:
                                if avg_demand < existing["avg_demand"]:
                                    is_better = True
                                elif avg_demand == existing["avg_demand"]:
                                    if give_rap_sum < existing["give_rap"]:
                                        is_better = True
                        
                        if is_better:
                            self.best_upgrades[target_id] = new_entry
            
            self.log(f"Found {combo_matches} potential unique target upgrades.")

    def find_items_in_value_range(self, min_val: float, max_val: float) -> List[dict]:
        # Use binary search on the pre-calculated keys
        start_idx = bisect_left(self.sorted_values_only, min_val)
        end_idx = bisect_right(self.sorted_values_only, max_val)
        return self.sorted_rolimons_values[start_idx:end_idx]

    def format_ids_with_count(self, item_ids: List[int], robux_added: int = 0) -> str:
        # Format: "ID, ID x 2, ID"
        counts = Counter(item_ids)
        parts = []
        for item_id in sorted(counts.keys()):
            count = counts[item_id]
            if count > 1:
                parts.append(f"{item_id} x {count}")
            else:
                parts.append(str(item_id))
        if robux_added > 0:
            parts.append(f"Robux {robux_added}")
        return ", ".join(parts)

    def format_names_output(self, result):
        give_names = [self.rolimons_items[i]["name"] for i in result["give_ids"]]
        if result.get("robux_added", 0) > 0:
            give_names.append(f"Robux {result['robux_added']}")
        get_name = self.rolimons_items[result["get_id"]]["name"]
        pct = result["overpay_pct"] * 100
        return f"Give: {', '.join(give_names)} ({result['give_value']:,}) | Get: {get_name} ({result['get_value']:,}) | Overpay: {pct:.2f}% | AvgDemand: {result['avg_demand']:.2f} | RAP: {result['give_rap']:,}"

    def export(self):
        exp_cfg = self.config.get("export", {})
        # Defaults to .txt now
        script_dir = os.path.dirname(os.path.abspath(__file__))
        
        ids_file_name = exp_cfg.get("upgrade_ids_file", "upgrade_results_ids.txt")
        names_file_name = exp_cfg.get("upgrade_names_file", "upgrade_results_names.txt")
        
        ids_file = os.path.join(script_dir, ids_file_name) if not os.path.isabs(ids_file_name) else ids_file_name
        names_file = os.path.join(script_dir, names_file_name) if not os.path.isabs(names_file_name) else names_file_name
        
        # Final Sorting
        # 1. Item Count (DSCENDING - 4 then 3)
        # 2. Target Value (Descending - High Value first)
        # 3. Target Demand (Descending - High demand first)
        # 4. Configurable:
        #    If Prioritize RAP: Give RAP (Asc), Give Avg Demand (Asc)
        #    Else: Give Avg Demand (Asc), Give RAP (Asc)
        
        def sort_key(x):
            count = len(x["give_ids"])
            # We want -count since we want Descending (4 then 3)
            
            target_val_inv = -x["get_value"] # Descending
            target_dem_inv = -x["target_demand"] # Descending
            
            if self.prioritize_rap:
                return (-count, target_val_inv, target_dem_inv, x["give_rap"], x["avg_demand"])
            else:
                return (-count, target_val_inv, target_dem_inv, x["avg_demand"], x["give_rap"])
        
        results_list = list(self.best_upgrades.values())
        sorted_results = sorted(results_list, key=sort_key)
        
        # Prepare Data for IDs File
        give_lines = []
        get_lines = []
        
        for r in sorted_results:
            robux = r.get("robux_added", 0)
            give_lines.append(self.format_ids_with_count(r["give_ids"], robux_added=robux))
            get_lines.append(str(r["get_id"]))
            
        # Write IDs File (Split Sections)
        with open(ids_file, "w") as f:
            f.write("=== GIVE ITEMS ===\n")
            f.write("\n".join(give_lines))
            f.write("\n\n")
            f.write("=== GET ITEMS ===\n")
            f.write("\n".join(get_lines))
            
        # Write Names File (Raw Lines)
        names_data = [self.format_names_output(r) for r in sorted_results]
        with open(names_file, "w") as f:
            f.write("\n".join(names_data))
            
        self.log(f"Exported {len(sorted_results)} unique results to {ids_file} and {names_file}")
        if self.max_robux_groups > 0:
            robux_used_count = sum(1 for r in sorted_results if r.get("robux_added", 0) > 0)
            self.log(f"  -> {robux_used_count} of these matched upgrades require Robux.")

    def run(self):
        if not self.fetch_rolimons_data(): return
        if not self.get_user_collectibles(): return
        self.find_upgrades()
        self.export()

def load_config():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(script_dir, "upgrade_config.json")
    
    # Only create default config if the file doesn't exist
    if not os.path.exists(config_path):
        default_config = {
            "user_id": 0,
            "robux": 0,
            "robux_group_amount": 100,
            "upgrade_targets": {"3_items": "5-7%", "4_items": "5-7%"},
            "blacklisted_ids": [],
            "blacklisted_uaids": [],
            "whitelisted_uaids": [],
            "whitelisted_ids": [],
            "include_unassigned_demand": False,
            "max_item_percentage": 100,
            "superset_prevention": True,
            "export": {
                "upgrade_ids_file": "upgrade_results_ids.txt",
                "upgrade_names_file": "upgrade_results_names.txt"
            }
        }
        try:
            with open(config_path, "w") as f:
                json.dump(default_config, f, indent=4)
            print(f"Created {config_path} with default values. Please edit it.")
        except:
            pass
        return default_config
    
    # File exists — read and parse it
    try:
        with open(config_path, "r") as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        print(f"Error: upgrade_config.json has invalid JSON: {e}")
        print("Please fix the JSON syntax and try again. Your config was NOT overwritten.")
        return None
    except Exception as e:
        print(f"Error reading upgrade_config.json: {e}")
        return None

def main():
    config = load_config()
    if not config:
        print("Error loading upgrade_config.json")
        return
    
    # Removed upgrade_mode check as this is a dedicated script

    finder = RolimonsUpgradeFinder(config)
    finder.run()

if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("\n" + "="*50)
        print("AN ERROR OCCURRED:")
        traceback.print_exc()
        print("="*50)
    finally:
        print("\nExecution finished.")
        input("Press Enter to close this window...")
