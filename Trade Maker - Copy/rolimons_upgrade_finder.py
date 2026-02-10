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
        self.verbose = True
        
        self.rolimons_items = {} # id -> data
        self.user_inventory = [] # list of item_ids (flattened)
        self.results = [] # list of ( [give_ids], target_id, overpay_pct )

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
            for item_id_str, item_data in data["items"].items():
                item_id = int(item_id_str)
                value = item_data[IDX_VALUE]
                if value == -1: continue # Skip items with no assigned value
                
                self.rolimons_items[item_id] = {
                    "id": item_id,
                    "name": item_data[IDX_NAME],
                    "acronym": item_data[IDX_ACRONYM],
                    "value": value,
                    "demand": item_data[IDX_DEMAND]
                }
                count += 1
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
                    if self.whitelisted_ids and asset_id not in self.whitelisted_ids:
                        continue
                    if not self.whitelisted_ids and asset_id in self.blacklisted_ids:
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
                return (float(parts[0])/100.0, float(parts[1])/100.0)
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
            
            # Generate combinations
            # We use distinct item instances from inventory. 
            # If inventory is [A, A, B], combinations(inv, 2) gives (A, A), (A, B), (A, B).
            # We need to be careful with unique identification if we need it, but for value calcs, just IDs are fine.
            # To avoid duplicates if we have multiple same items effectively being same combo:
            # We can use set of sorted tuples to de-dupe combos of same ItemIDs if we don't care WHICH copy of item it is.
            
            unique_combos = set()
            
            # Check if we have enough items
            if len(self.user_inventory) < count:
                continue

            inv_combos = combinations(self.user_inventory, count)
            
            if tqdm:
                # Approximate count for progress bar is hard with unique set, so we just wrap
                inv_combos = tqdm(inv_combos, desc=f"Scanning {count}-item combos", disable=not self.verbose)

            combo_matches = 0
            
            for combo in inv_combos:
                combo_ids = tuple(sorted(combo))
                if combo_ids in unique_combos:
                    continue
                unique_combos.add(combo_ids)
                
                # Calculate Total Value
                total_value = sum(self.rolimons_items[i]["value"] for i in combo_ids)
                
                # Formula: TotalValue = TargetValue * (1 + Overpay)
                # So TargetValue = TotalValue / (1 + Overpay)
                # We have a range of overpay [min, max]
                # Target range:
                # Max Target Value = TotalValue / (1 + MinOverpay)  (Lower overpay -> Higher target value possible)
                # Min Target Value = TotalValue / (1 + MaxOverpay)
                
                target_val_min = total_value / (1.0 + max_overpay)
                target_val_max = total_value / (1.0 + min_overpay)
                
                # Find valid targets in Rolimons DB
                potential_targets = self.find_items_in_value_range(target_val_min, target_val_max)
                
                for target in potential_targets:
                    # Target cannot be one of the items we are giving (usually upgrades are for items we DON'T have, but even if we do, we swap)
                    # User didn't specify, but typically upgrade implies getting something new or higher value.
                    # We just record it.
                    
                    # Check demand of target
                    if not self.include_unassigned and target["demand"] == -1:
                        continue
                        
                    # Calculate actual overpay for this specific pairing
                    # TotalValue = TargetValue * (1 + x) -> x = (TotalValue / TargetValue) - 1
                    actual_overpay = (total_value / target["value"]) - 1.0
                    
                    self.results.append({
                        "give_ids": list(combo_ids),
                        "get_id": target["id"],
                        "give_value": total_value,
                        "get_value": target["value"],
                        "overpay_pct": actual_overpay
                    })
                    combo_matches += 1
            
            self.log(f"Found {combo_matches} potential {count}-item upgrades.")

    def find_items_in_value_range(self, min_val: float, max_val: float) -> List[dict]:
        matches = []
        for item in self.rolimons_items.values():
            if min_val <= item["value"] <= max_val:
                matches.append(item)
        return matches

    def format_ids_output(self, result):
        # Format: "GiveID1, GiveID2... -> GetID" ??
        # Or standard "GiveID1, GiveID2" and logic elsewhere handles the rest?
        # User said "exporting to 2 seperate .jsons" like old one.
        # Old export was: "id x count, id x count" (Just the combo).
        # But here we have a Target.
        # I will format: "Give: ID, ID... | Get: ID"
        give_str = ", ".join(map(str, result["give_ids"]))
        return f"Give: {give_str} | Get: {result['get_id']}"

    def format_names_output(self, result):
        give_names = [self.rolimons_items[i]["name"] for i in result["give_ids"]]
        get_name = self.rolimons_items[result["get_id"]]["name"]
        pct = result["overpay_pct"] * 100
        return f"Give: {', '.join(give_names)} ({result['give_value']:,}) | Get: {get_name} ({result['get_value']:,}) | Overpay: {pct:.2f}%"

    def export(self):
        exp_cfg = self.config.get("export", {})
        ids_file = exp_cfg.get("upgrade_ids_file", "upgrade_results_ids.json")
        names_file = exp_cfg.get("upgrade_names_file", "upgrade_results_names.json")
        
        # Sort results by efficiency or value? 
        # Maybe by Give Value descending
        sorted_results = sorted(self.results, key=lambda x: x["give_value"], reverse=True)
        
        ids_data = [self.format_ids_output(r) for r in sorted_results]
        names_data = [self.format_names_output(r) for r in sorted_results]
        
        with open(ids_file, "w") as f:
            json.dump(ids_data, f, indent=2)
        with open(names_file, "w") as f:
            json.dump(names_data, f, indent=2)
            
        self.log(f"Exported {len(self.results)} results to {ids_file} and {names_file}")

    def run(self):
        if not self.fetch_rolimons_data(): return
        if not self.get_user_collectibles(): return
        self.find_upgrades()
        self.export()

def load_config():
    try:
        with open("config.json", "r") as f:
            return json.load(f)
    except:
        return None

def main():
    config = load_config()
    if not config:
        print("Error loading config.json")
        return
    
    if not config.get("upgrade_mode", False):
        print("Upgrade mode is disabled in config.")
        return

    finder = RolimonsUpgradeFinder(config)
    finder.run()

if __name__ == "__main__":
    main()
