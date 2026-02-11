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
        self.whitelisted_ids = set(config.get("whitelisted_ids", []))
        self.include_unassigned = config.get("include_unassigned_demand", False)
        self.prioritize_rap = config.get("prioritize_rap_over_demand", False)
        self.verbose = True
        
        self.rolimons_items = {} # id -> data
        self.sorted_rolimons_values = [] # list of (value, item_data) for binary search
        self.sorted_values_only = [] # list of just values for bisect
        self.user_inventory = [] # list of item_ids (flattened)
        self.best_upgrades = {} # target_id -> best_combo_dict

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
                if value == -1: continue # Skip items with no assigned value
                
                item_obj = {
                    "id": item_id,
                    "name": item_data[IDX_NAME],
                    "acronym": item_data[IDX_ACRONYM],
                    "value": value,
                    "rap": item_data[IDX_RAP],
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
        
        items_found = []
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
                    # Filter: isOnHold
                    if asset.get("isOnHold"):
                        continue
                        
                    asset_id = asset.get("assetId")
                    
                    # Check if tracked by Rolimons (has value)
                    if asset_id not in self.rolimons_items:
                        continue
                        
                    # Apply Whitelist/Blacklist to source items
                    if self.whitelisted_ids:
                        if asset_id not in self.whitelisted_ids:
                            continue
                    elif asset_id in self.blacklisted_ids:
                        continue
                        
                    items_found.append(asset_id)
                    
                cursor = data.get("nextPageCursor")
                if not cursor:
                    break
            except Exception as e:
                self.log(f"Error fetching inventory: {e}")
                return False
                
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
                
                target_val_min = total_value / (1.0 + max_overpay)
                target_val_max = total_value / (1.0 + min_overpay)
                
                # Find valid targets in Rolimons DB
                potential_targets = self.find_items_in_value_range(target_val_min, target_val_max)
                
                for target in potential_targets:
                    # Check demand of target
                    if not self.include_unassigned and target["demand"] == -1:
                        continue

                    # Apply Whitelist/Blacklist to TARGET
                    if self.whitelisted_ids:
                        if target["id"] not in self.whitelisted_ids:
                            continue
                    elif target["id"] in self.blacklisted_ids:
                        continue
                        
                    # Calculate stats
                    actual_overpay = (total_value / target["value"]) - 1.0
                    avg_demand = sum(self.rolimons_items[i]["demand"] for i in combo_ids) / len(combo_ids)
                    total_rap = 0 # Need to fetch RAP? Inventory doesn't have it, need to fetch from rolimons_items?
                    # rolimons_items doesn't have RAP stored in my init!
                    # Wait, IDX_RAP = 2. I need to store RAP in init.
                    
                    # Logic Correction: I need RAP in self.rolimons_items to calculate total RAP.
                    # I'll patch fetches in a second to include RAP. Assuming I have it:
                    give_rap_sum = sum(self.rolimons_items[i].get("rap", 0) for i in combo_ids) 
                    
                    new_entry = {
                        "give_ids": list(combo_ids),
                        "get_id": target["id"],
                        "give_value": total_value,
                        "get_value": target["value"],
                        "overpay_pct": actual_overpay,
                        "avg_demand": avg_demand,
                        "give_rap": give_rap_sum,
                        "target_demand": target["demand"]
                    }
                    
                    # Deduplication Logic
                    target_id = target["id"]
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

    def format_ids_with_count(self, item_ids: List[int]) -> str:
        # Format: "ID, ID x 2, ID"
        counts = Counter(item_ids)
        parts = []
        for item_id in sorted(counts.keys()):
            count = counts[item_id]
            if count > 1:
                parts.append(f"{item_id} x {count}")
            else:
                parts.append(str(item_id))
        return ", ".join(parts)

    def format_names_output(self, result):
        give_names = [self.rolimons_items[i]["name"] for i in result["give_ids"]]
        get_name = self.rolimons_items[result["get_id"]]["name"]
        pct = result["overpay_pct"] * 100
        return f"Give: {', '.join(give_names)} ({result['give_value']:,}) | Get: {get_name} ({result['get_value']:,}) | Overpay: {pct:.2f}% | AvgDemand: {result['avg_demand']:.2f} | RAP: {result['give_rap']:,}"

    def export(self):
        exp_cfg = self.config.get("export", {})
        # Defaults to .txt now
        ids_file = exp_cfg.get("upgrade_ids_file", "upgrade_results_ids.txt")
        names_file = exp_cfg.get("upgrade_names_file", "upgrade_results_names.txt")
        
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
            give_lines.append(self.format_ids_with_count(r["give_ids"]))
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

    def run(self):
        if not self.fetch_rolimons_data(): return
        if not self.get_user_collectibles(): return
        self.find_upgrades()
        self.export()

def load_config():
    try:
        with open("upgrade_config.json", "r") as f:
            return json.load(f)
    except:
        default_config = {
            "user_id": 0,
            "upgrade_targets": {"3_items": "5-7%", "4_items": "5-7%"},
            "blacklisted_ids": [],
            "whitelisted_ids": [],
            "include_unassigned_demand": False,
            "export": {
                "upgrade_ids_file": "upgrade_results_ids.txt",
                "upgrade_names_file": "upgrade_results_names.txt"
            }
        }
        try:
            with open("upgrade_config.json", "w") as f:
                json.dump(default_config, f, indent=4)
            print("Created upgrade_config.json with default values. Please edit it.")
        except:
            pass
        return default_config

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
