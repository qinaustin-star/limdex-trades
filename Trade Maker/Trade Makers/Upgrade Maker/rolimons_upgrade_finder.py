#!/usr/bin/env python3
"""
Rolimons Upgrade Finder
Scans user inventory and finds 3-4 item combinations to upgrade into a single
target item based on value and overpay percentage.
"""

import json
import sys
import time
import re
import os
import math
import traceback
from itertools import combinations
from collections import Counter
from bisect import bisect_left, bisect_right
from typing import Dict, List, Optional, Set, Tuple, Union

# Add project root to sys.path to find 'rolimons' package
script_dir = os.path.dirname(os.path.abspath(__file__))
root_dir = os.path.abspath(os.path.join(script_dir, "..", ".."))
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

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

try:
    from drop_detection.drop_detection import apply_drop_detection
    DROP_DETECTION_AVAILABLE = True
except ImportError:
    DROP_DETECTION_AVAILABLE = False
    print("Warning: drop_detection package not found. Drop detection feature unavailable.")


# API Configuration
ROLIMONS_API_URL = "https://api.rolimons.com/items/v3/itemdetails"
ROBLOX_INVENTORY_URL = (
    "https://trades.roblox.com/v2/users/{user_id}/tradableItems"
    "?sortBy=CreationTime&sortOrder=2&limit=100"
)
REQUEST_TIMEOUT = 30
MAX_RETRIES = 3
RETRY_DELAY = 2

# Data indices
IDX_NAME   = 0
IDX_ACRONYM = 1
IDX_RAP    = 2
IDX_VALUE  = 3
IDX_DEMAND = 5
IDX_PROJECTED = 7


class RolimonsUpgradeFinder:
    def __init__(self, config: dict):
        self.config = config
        self.user_id           = config.get("user_id")
        self.upgrade_targets   = config.get("upgrade_targets", {})
        self.blacklisted_ids   = set(config.get("blacklisted_ids", []))
        self.blacklisted_ccids = set(config.get("blacklisted_ccids", []))
        self.whitelisted_ccids = set(config.get("whitelisted_ccids", []))
        self.whitelisted_ids   = set(config.get("whitelisted_ids", []))
        self.cookie            = config.get("ROBLOSECURITY_COOKIE", "")
        self.include_unassigned = config.get("include_unassigned_demand", False)
        self.prioritize_rap    = config.get("prioritize_rap_over_demand", False)
        self.exclude_bundles   = config.get("exclude_bundles", True)
        self.max_target_value  = config.get("max_target_value", None)  # None = no limit
        self.max_item_percentage = config.get("max_item_percentage", 100) / 100.0
        self.superset_prevention = config.get("superset_prevention", True)
        self.robux             = config.get("robux", 0)
        self.robux_group_amount = config.get("robux_group_amount", 100)
        self.max_robux_groups  = self.robux // self.robux_group_amount if self.robux_group_amount > 0 else 0
        self.robux_tolerance_pct = config.get("robux_tolerance_pct", 10)
        self.drop_detection_config = config.get("drop_detection", {})
        self.verbose           = True

        self.custom_values: Dict[int, int] = self._load_custom_values()
        self.target_values: Dict[int, float] = self._load_target_values()

        self.rolimons_items: Dict[int, dict] = {}
        self.sorted_rolimons_values: List[dict] = []
        self.sorted_values_only: List[float] = []
        self.user_inventory: List[int] = []
        self.best_upgrades: Dict[int, dict] = {}
        self.valid_subsets: Dict[int, list] = {}

    def _load_target_values(self) -> Dict[int, float]:
        target_vals = {}
        script_dir = os.path.dirname(os.path.abspath(__file__))
        target_values_file = os.path.join(script_dir, "target_values.txt")
        
        if not os.path.exists(target_values_file):
            try:
                with open(target_values_file, "w") as f:
                    f.write("# Format: ASSETID:AIM_VALUE\n")
                    f.write("# Example: 35000:40000\n")
            except Exception:
                pass
            return target_vals
            
        try:
            with open(target_values_file, "r") as f:
                for line in f:
                    line = line.split('#')[0].strip()
                    if not line:
                        continue
                    parts = line.split(':')
                    if len(parts) == 2:
                        try:
                            asset_id = int(parts[0].strip())
                            value = float(parts[1].strip())
                            target_vals[asset_id] = value
                        except ValueError:
                            pass
            if target_vals and self.verbose:
                print(f"Loaded {len(target_vals)} custom target values from target_values.txt")
        except Exception as e:
            if self.verbose:
                print(f"Error loading target values: {e}")
            
        return target_vals

    def _load_custom_values(self) -> Dict[int, int]:
        custom_vals = {}
        script_dir = os.path.dirname(os.path.abspath(__file__))
        custom_values_file = os.path.join(script_dir, "custom_values.txt")
        
        if not os.path.exists(custom_values_file):
            try:
                with open(custom_values_file, "w") as f:
                    f.write("# Format: ASSETID:VALUE\n")
                    f.write("# Example: 35000:40000\n")
            except Exception:
                pass
            return custom_vals
            
        try:
            with open(custom_values_file, "r") as f:
                for line in f:
                    line = line.split('#')[0].strip()
                    if not line:
                        continue
                    parts = line.split(':')
                    if len(parts) == 2:
                        try:
                            asset_id = int(parts[0].strip())
                            value = int(parts[1].strip())
                            custom_vals[asset_id] = value
                        except ValueError:
                            pass
            if custom_vals and self.verbose:
                print(f"Loaded {len(custom_vals)} custom values from custom_values.txt")
        except Exception as e:
            if self.verbose:
                print(f"Error loading custom values: {e}")
            
        return custom_vals

    def get_item_give_value(self, item_id: int) -> int:
        return self.custom_values.get(item_id, self.rolimons_items[item_id]["value"])

    def log(self, msg: str):
        if self.verbose:
            print(msg)

    # ------------------------------------------------------------------
    # Data Fetching
    # ------------------------------------------------------------------

    def fetch_rolimons_data(self) -> bool:
        self.log("Fetching Rolimons data...")
        for attempt in range(MAX_RETRIES):
            try:
                resp = requests.get(
                    ROLIMONS_API_URL,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                    timeout=REQUEST_TIMEOUT
                )
                resp.raise_for_status()
                data = resp.json()

                if not data.get("success"):
                    self.log(f"API returned unsuccessful response (attempt {attempt + 1}/{MAX_RETRIES})")
                    if attempt < MAX_RETRIES - 1:
                        time.sleep(RETRY_DELAY)
                        continue
                    return False

                count = 0
                items_list = []
                
                raw_assets = data.get("assets", {})
                raw_bundles = data.get("bundles", {})

                all_items = {}
                all_items.update(raw_assets)
                all_items.update(raw_bundles)
                
                if self.exclude_bundles:
                    self.log(f"Retrieved {len(all_items)} items from Rolimons (Bundles will be excluded from targets: {len(raw_bundles)})")
                else:
                    self.log(f"Retrieved {len(all_items)} items from Rolimons (Assets: {len(raw_assets)}, Bundles: {len(raw_bundles)})")
                
                for item_id_str, item_data in all_items.items():
                    item_id = int(item_id_str)
                    value   = item_data[IDX_VALUE]
                    rap     = item_data[IDX_RAP]
                    is_bundle = item_id_str in raw_bundles

                    effective_value = value if value != -1 else rap
                    if effective_value is None or effective_value <= 0:
                        continue

                    item_obj = {
                        "id":     item_id,
                        "name":   item_data[IDX_NAME],
                        "acronym": item_data[IDX_ACRONYM],
                        "value":  effective_value,
                        "rap":    rap,
                        "demand": item_data[IDX_DEMAND],
                        "is_valued": (value != -1),
                        "is_projected": (item_data[IDX_PROJECTED] == 1),
                        "is_bundle": is_bundle
                    }
                    self.rolimons_items[item_id] = item_obj
                    
                    if self.exclude_bundles and is_bundle:
                        continue
                        
                    items_list.append(item_obj)
                    count += 1

                self.sorted_rolimons_values = sorted(items_list, key=lambda x: x["value"])
                self.sorted_values_only = [x["value"] for x in self.sorted_rolimons_values]
                self.log(f"Loaded {count} items with values from Rolimons as potential targets.")
                return True

            except Exception as e:
                self.log(f"Error fetching Rolimons data: {e} (attempt {attempt + 1}/{MAX_RETRIES})")
                if attempt < MAX_RETRIES - 1:
                    time.sleep(RETRY_DELAY)

        self.log("Failed to fetch Rolimons data after all retries.")
        return False

    def get_user_collectibles(self) -> bool:
        if not self.user_id:
            self.log("Error: No user_id specified in config.")
            return False

        url = ROBLOX_INVENTORY_URL.format(user_id=self.user_id)
        self.log(f"Fetching tradable inventory for User ID {self.user_id}...")

        cookies = {".ROBLOSECURITY": self.cookie} if self.cookie else {}
        asset_total_counts: Dict[int, int] = {}
        asset_hold_counts:  Dict[int, int] = {}
        cursor = ""

        while True:
            fetch_url = url + (f"&cursor={cursor}" if cursor else "")
            try:
                resp = requests.get(fetch_url, cookies=cookies, timeout=REQUEST_TIMEOUT)
                if resp.status_code == 429:
                    self.log("Rate limited, waiting...")
                    time.sleep(5)
                    continue
                resp.raise_for_status()
                data = resp.json()


                for item in data.get("items", []):
                    item_type      = item.get("itemTarget", {}).get("itemType")
                    target_id_str  = item.get("itemTarget", {}).get("targetId")
                    item_name      = item.get("itemName")

                    mapped_asset_id = int(target_id_str) if target_id_str else None

                    if not mapped_asset_id:
                        self.log(f"  Skipping item '{item_name}': Could not find target ID.")
                        continue
                    if mapped_asset_id not in self.rolimons_items:
                        self.log(f"  Skipping item '{item_name}' (ID: {mapped_asset_id}): Not found in Rolimons item data.")
                        continue

                    instances = item.get("instances", [])
                    for inst in instances:
                        ccid        = inst.get("collectibleItemInstanceId")
                        is_on_hold  = inst.get("isOnHold", False)

                        if ccid and ccid in self.blacklisted_ccids:
                            self.log(f"  Skipping item instance (CCID: {ccid}): Blacklisted in config.")
                            continue

                        asset_total_counts[mapped_asset_id] = (
                            asset_total_counts.get(mapped_asset_id, 0) + 1
                        )

                        if is_on_hold:
                            if ccid and ccid in self.whitelisted_ccids:
                                self.log(
                                    f"  Item {mapped_asset_id} (CCID: {ccid}) is on hold "
                                    f"but whitelisted. Ignoring hold."
                                )
                            else:
                                asset_hold_counts[mapped_asset_id] = (
                                    asset_hold_counts.get(mapped_asset_id, 0) + 1
                                )

                cursor = data.get("nextPageCursor")
                if not cursor:
                    break

            except Exception as e:
                self.log(f"Error fetching inventory: {e}")
                return False

        items_found = []
        for asset_id, total in asset_total_counts.items():
            held   = asset_hold_counts.get(asset_id, 0)
            usable = total - held
            if held > 0:
                self.log(
                    f"  Item {asset_id} ({self.rolimons_items[asset_id]['name']}): "
                    f"{total} total, {held} on hold, using {usable}"
                )
            for _ in range(usable):
                items_found.append(asset_id)

        self.user_inventory = sorted(items_found)
        self.log(f"Found {len(self.user_inventory)} eligible items in inventory.")
        return True

    # ------------------------------------------------------------------
    # Drop Detection  (targets only)
    # ------------------------------------------------------------------

    def apply_drop_detection_to_targets(self) -> None:
        """
        Run drop detection on the pool of potential upgrade target items.

        This filters self.rolimons_items, self.sorted_rolimons_values, and
        self.sorted_values_only so that flagged items cannot appear as upgrade
        targets during find_upgrades().

        Inventory items are NOT affected — only the target pool is filtered.
        """
        if not DROP_DETECTION_AVAILABLE:
            self.log("Drop detection module not found. Skipping.")
            return

        if not self.drop_detection_config.get("enabled", False):
            self.log("Drop detection is disabled in config. Skipping.")
            return

        script_dir = os.path.dirname(os.path.abspath(__file__))

        # Run drop detection against the full rolimons item pool (target candidates)
        filtered = apply_drop_detection(
            items=self.rolimons_items,
            dd_config=self.drop_detection_config,
            already_blacklisted=self.blacklisted_ids,
            script_dir=script_dir
        )

        # Identify which IDs were removed
        removed_ids: Set[int] = set(self.rolimons_items.keys()) - set(filtered.keys())

        if removed_ids:
            # Rebuild sorted structures used by find_items_in_value_range()
            # We keep self.rolimons_items intact so that inventory value lookup still works.
            remaining = [item for item in self.sorted_rolimons_values
                         if item["id"] not in removed_ids]
            self.sorted_rolimons_values = remaining
            self.sorted_values_only     = [x["value"] for x in remaining]

            self.log(
                f"[Drop Detection] Target pool reduced by {len(removed_ids):,} items. "
                f"{len(remaining):,} potential targets remain."
            )

    # ------------------------------------------------------------------
    # Core Logic
    # ------------------------------------------------------------------

    def parse_percentage_range(self, range_str: str) -> Tuple[float, float]:
        """Returns (min_pct, max_pct) as decimals, e.g. '5-7%' -> (0.05, 0.07)."""
        try:
            parts = [s.strip().replace("%", "") for s in range_str.split("-")]
            if len(parts) == 1:
                val = float(parts[0]) / 100.0
                return (val, val)
            elif len(parts) == 2:
                v1, v2 = float(parts[0]) / 100.0, float(parts[1]) / 100.0
                return (min(v1, v2), max(v1, v2))
        except Exception:
            pass
        return (0.0, 0.0)

    def find_upgrades(self):
        target_4_str = self.upgrade_targets.get("4_items", "0-0%")
        min_4, max_4 = self.parse_percentage_range(str(target_4_str))
        avg_pct_4 = (min_4 + max_4) / 2.0

        for count in [3, 4]:
            key        = f"{count}_items"
            target_str = self.upgrade_targets.get(key)
            if not target_str:
                continue

            min_overpay, max_overpay = self.parse_percentage_range(str(target_str))
            avg_pct_N = (min_overpay + max_overpay) / 2.0
            margin_N = (max_overpay - min_overpay) / 2.0

            self.log(
                f"\nProcessing {count}-item upgrades "
                f"(Overpay: {min_overpay*100:.1f}% - {max_overpay*100:.1f}%)..."
            )
            if self.max_robux_groups > 0:
                self.log(
                    f"Robux Feature ENABLED: Up to {self.max_robux_groups} groups "
                    f"of {self.robux_group_amount} R$ will be used to hit the middle overpay."
                )

            unique_combos: Set[tuple] = set()

            if len(self.user_inventory) < count:
                continue

            inv_combos = combinations(self.user_inventory, count)

            if tqdm:
                inv_combos = tqdm(
                    inv_combos,
                    desc=f"Scanning {count}-item combos",
                    disable=not self.verbose
                )

            combo_matches = 0

            for combo in inv_combos:
                combo_ids = tuple(sorted(combo))
                if combo_ids in unique_combos:
                    continue
                unique_combos.add(combo_ids)

                total_value = sum(self.get_item_give_value(i) for i in combo_ids)

                if self.max_item_percentage < 1.0:
                    max_allowed_val = total_value * self.max_item_percentage
                    if any(self.get_item_give_value(i) > max_allowed_val for i in combo_ids):
                        continue

                max_robux      = self.max_robux_groups * self.robux_group_amount
                target_val_min = total_value / (1.0 + max_overpay)
                target_val_max = (total_value + max_robux) / (1.0 + min_overpay)

                potential_targets = self.find_items_in_value_range(target_val_min, target_val_max)

                targets_to_evaluate = []
                for target in potential_targets:
                    if target["id"] not in self.target_values:
                        targets_to_evaluate.append((target, False))
                
                for custom_id, base_aim_value in self.target_values.items():
                    if custom_id not in self.rolimons_items:
                        continue
                    
                    adjustment_pct = avg_pct_N - avg_pct_4
                    adjusted_aim_value = base_aim_value * (1.0 + adjustment_pct)
                    lower_bound = adjusted_aim_value * (1.0 - margin_N)
                    upper_bound = adjusted_aim_value * (1.0 + margin_N)
                    
                    if total_value + max_robux < lower_bound:
                        continue
                    if total_value > upper_bound:
                        continue
                    
                    target_obj = self.rolimons_items[custom_id]
                    if self.exclude_bundles and target_obj.get("is_bundle", False):
                        continue
                    
                    targets_to_evaluate.append((target_obj, True))

                for target, is_custom in targets_to_evaluate:
                    target_id = target["id"]

                    # Superset prevention
                    if count == 4 and self.superset_prevention:
                        if target_id in self.valid_subsets:
                            current_set = frozenset(combo_ids)
                            if any(subset.issubset(current_set)
                                   for subset in self.valid_subsets[target_id]):
                                continue

                    # Demand filter on target
                    if not self.include_unassigned and target["demand"] == -1:
                        continue

                    # Max target value filter
                    if self.max_target_value is not None and target["value"] > self.max_target_value:
                        continue

                    # Whitelist/blacklist on target
                    if self.whitelisted_ids:
                        if target["id"] not in self.whitelisted_ids:
                            continue
                    elif target["id"] in self.blacklisted_ids:
                        continue

                    give_rap_sum = sum(
                        self.rolimons_items[i].get("rap", 0) for i in combo_ids
                    )

                    robux_added = 0
                    if not is_custom:
                        items_only_overpay = (total_value / target["value"]) - 1.0

                        if items_only_overpay < min_overpay - 1e-7:
                            mid_overpay  = (min_overpay + max_overpay) / 2.0
                            robux_needed = target["value"] * (1.0 + mid_overpay) - total_value
                            if self.robux_group_amount > 0:
                                groups_to_add  = int(robux_needed // self.robux_group_amount)
                                groups_used    = min(max(0, groups_to_add), self.max_robux_groups)
                                robux_added    = groups_used * self.robux_group_amount

                                max_robux_by_rap = int(0.5 * give_rap_sum)
                                if robux_added > max_robux_by_rap:
                                    robux_added = (
                                        max_robux_by_rap // self.robux_group_amount
                                    ) * self.robux_group_amount

                        actual_overpay = ((total_value + robux_added) / target["value"]) - 1.0

                        if actual_overpay < min_overpay - 1e-6 or actual_overpay > max_overpay + 1e-6:
                            continue
                    else:
                        base_aim_value = self.target_values[target_id]
                        adjustment_pct = avg_pct_N - avg_pct_4
                        adjusted_aim_value = base_aim_value * (1.0 + adjustment_pct)
                        lower_bound = adjusted_aim_value * (1.0 - margin_N)
                        upper_bound = adjusted_aim_value * (1.0 + margin_N)

                        if total_value < adjusted_aim_value:
                            robux_needed = adjusted_aim_value - total_value
                            if self.robux_group_amount > 0:
                                groups_to_add  = int(robux_needed // self.robux_group_amount)
                                groups_used    = min(max(0, groups_to_add), self.max_robux_groups)
                                robux_added    = groups_used * self.robux_group_amount

                                max_robux_by_rap = int(0.5 * give_rap_sum)
                                if robux_added > max_robux_by_rap:
                                    robux_added = (
                                        max_robux_by_rap // self.robux_group_amount
                                    ) * self.robux_group_amount

                        final_give_value = total_value + robux_added
                        if not (lower_bound - 1e-6 <= final_give_value <= upper_bound + 1e-6):
                            continue
                        
                        actual_overpay = (final_give_value / adjusted_aim_value) - 1.0

                    avg_demand = sum(
                        self.rolimons_items[i]["demand"] for i in combo_ids
                    ) / len(combo_ids)

                    new_entry = {
                        "give_ids":     list(combo_ids),
                        "get_id":       target["id"],
                        "give_value":   total_value + robux_added,
                        "get_value":    target["value"],
                        "overpay_pct":  actual_overpay,
                        "avg_demand":   avg_demand,
                        "give_rap":     give_rap_sum,
                        "target_demand": target["demand"],
                        "robux_added":  robux_added
                    }

                    # Track valid subset for 4-item superset prevention
                    if count == 3 and self.superset_prevention:
                        if target_id not in self.valid_subsets:
                            self.valid_subsets[target_id] = []
                        self.valid_subsets[target_id].append(frozenset(combo_ids))

                    if target_id not in self.best_upgrades:
                        self.best_upgrades[target_id] = new_entry
                        combo_matches += 1
                    else:
                        existing  = self.best_upgrades[target_id]
                        is_better = False

                        new_robux = robux_added
                        old_robux = existing.get("robux_added", 0)

                        robux_diff     = abs(new_robux - old_robux)
                        max_robux_val  = max(new_robux, old_robux)
                        robux_pct_diff = 0.0
                        if max_robux_val > 0:
                            robux_pct_diff = (robux_diff / max_robux_val) * 100.0

                        if robux_diff > 0 and robux_pct_diff > self.robux_tolerance_pct:
                            if new_robux < old_robux:
                                is_better = True
                        else:
                            new_count = len(new_entry["give_ids"])
                            old_count = len(existing["give_ids"])

                            if new_count > old_count:
                                is_better = True
                            elif new_count == old_count:
                                if actual_overpay < existing["overpay_pct"] - 0.0001:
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
        """Binary search on pre-sorted value list."""
        start_idx = bisect_left(self.sorted_values_only, min_val)
        end_idx   = bisect_right(self.sorted_values_only, max_val)
        return self.sorted_rolimons_values[start_idx:end_idx]

    # ------------------------------------------------------------------
    # Formatting & Export
    # ------------------------------------------------------------------

    def format_ids_with_count(self, item_ids: List[int], robux_added: int = 0) -> str:
        counts = Counter(item_ids)
        parts  = []
        for item_id in sorted(counts.keys()):
            count = counts[item_id]
            if count > 1:
                parts.append(f"{item_id} x {count}")
            else:
                parts.append(str(item_id))
        if robux_added > 0:
            parts.append(f"Robux {robux_added}")
        return ", ".join(parts)

    def format_names_output(self, result: dict) -> str:
        give_names = [self.rolimons_items[i]["name"] for i in result["give_ids"]]
        if result.get("robux_added", 0) > 0:
            give_names.append(f"Robux {result['robux_added']}")
        get_name = self.rolimons_items[result["get_id"]]["name"]
        pct      = result["overpay_pct"] * 100
        return (
            f"Give: {', '.join(give_names)} ({result['give_value']:,}) | "
            f"Get: {get_name} ({result['get_value']:,}) | "
            f"Overpay: {pct:.2f}% | "
            f"AvgDemand: {result['avg_demand']:.2f} | "
            f"RAP: {result['give_rap']:,}"
        )

    def export(self):
        exp_cfg    = self.config.get("export", {})
        script_dir = os.path.dirname(os.path.abspath(__file__))

        ids_file_name   = exp_cfg.get("upgrade_ids_file", "upgrade_results_ids.txt")
        names_file_name = exp_cfg.get("upgrade_names_file", "upgrade_results_names.txt")

        ids_file   = (
            os.path.join(script_dir, ids_file_name)
            if not os.path.isabs(ids_file_name) else ids_file_name
        )
        names_file = (
            os.path.join(script_dir, names_file_name)
            if not os.path.isabs(names_file_name) else names_file_name
        )

        def sort_key(x):
            count          = len(x["give_ids"])
            target_val_inv = -x["get_value"]
            target_dem_inv = -x["target_demand"]
            if self.prioritize_rap:
                return (-count, target_val_inv, target_dem_inv, x["give_rap"], x["avg_demand"])
            else:
                return (-count, target_val_inv, target_dem_inv, x["avg_demand"], x["give_rap"])

        results_list   = list(self.best_upgrades.values())
        sorted_results = sorted(results_list, key=sort_key)

        give_lines = []
        get_lines  = []
        for r in sorted_results:
            robux = r.get("robux_added", 0)
            give_lines.append(self.format_ids_with_count(r["give_ids"], robux_added=robux))
            get_lines.append(str(r["get_id"]))

        with open(ids_file, "w") as f:
            f.write("=== GIVE ITEMS ===\n")
            f.write("\n".join(give_lines))
            f.write("\n\n")
            f.write("=== GET ITEMS ===\n")
            f.write("\n".join(get_lines))

        names_data = [self.format_names_output(r) for r in sorted_results]
        with open(names_file, "w") as f:
            f.write("\n".join(names_data))

        self.log(f"Exported {len(sorted_results)} unique results to {ids_file} and {names_file}")
        if self.max_robux_groups > 0:
            robux_used_count = sum(1 for r in sorted_results if r.get("robux_added", 0) > 0)
            self.log(f"  -> {robux_used_count} of these matched upgrades require Robux.")

    # ------------------------------------------------------------------
    # Run
    # ------------------------------------------------------------------

    def run(self):
        """
        Execute the upgrade finding process.

        Pipeline:
            1. fetch_rolimons_data()            — Pull all Rolimons item data.
            2. get_user_collectibles()           — Fetch the user's tradable inventory.
            3. apply_drop_detection_to_targets() — Remove drop-risk items from target pool.
            4. find_upgrades()                   — Find valid upgrade combos.
            5. export()                          — Write results to file.
        """
        # Step 1
        if not self.fetch_rolimons_data():
            return
        # Step 2
        if not self.get_user_collectibles():
            return
        # Step 3: Drop detection on potential targets only
        self.apply_drop_detection_to_targets()
        # Step 4
        self.find_upgrades()
        # Step 5
        self.export()


# ---------------------------------------------------------------------------
# Config Loading
# ---------------------------------------------------------------------------

def load_config() -> Optional[dict]:
    script_dir  = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(script_dir, "upgrade_config.json")

    if not os.path.exists(config_path):
        default_config = {
            "user_id": 0,
            "ROBLOSECURITY_COOKIE": "",
            "robux": 0,
            "robux_group_amount": 100,
            "robux_tolerance_pct": 10,
            "upgrade_targets": {"3_items": "5-7%", "4_items": "5-7%"},
            "blacklisted_ids": [],
            "blacklisted_ccids": [],
            "whitelisted_ccids": [],
            "whitelisted_ids": [],
            "include_unassigned_demand": False,
            "exclude_bundles": True,
            "max_target_value": None,
            "max_item_percentage": 100,
            "superset_prevention": True,
            "drop_detection": {
                "enabled": False,
                "drop_whitelist": [],
                "max_value_threshold": 100000,
                "price_ranges": {
                    "0-5000": 50,
                    "5001-20000": 100,
                    "20001-100000": 200
                },
                "log_file": "dropped_items.txt"
            },
            "export": {
                "upgrade_ids_file": "upgrade_results_ids.txt",
                "upgrade_names_file": "upgrade_results_names.txt"
            }
        }
        try:
            with open(config_path, "w") as f:
                json.dump(default_config, f, indent=4)
            print(f"Created {config_path} with default values. Please edit it.")
        except Exception:
            pass
        return default_config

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


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    config = load_config()
    if not config:
        print("Error loading upgrade_config.json")
        return

    dd_config  = config.get("drop_detection", {})
    dd_enabled = dd_config.get("enabled", False)

    print("=" * 60)
    print("  Rolimons Upgrade Finder")
    print("=" * 60)
    print(f"\n  Exclude Bundles: {'YES' if config.get('exclude_bundles', True) else 'NO'}")
    max_tv = config.get("max_target_value", None)
    print(f"  Max Target Value: {f'{max_tv:,}' if max_tv is not None else 'No limit'}")
    print(f"  Drop Detection: {'ENABLED' if dd_enabled else 'DISABLED'}")
    if dd_enabled:
        print(f"    Max value threshold:  {dd_config.get('max_value_threshold', 100000):,}")
        print(f"    Drop whitelist IDs:   {len(dd_config.get('drop_whitelist', []))}")
        print(f"    Price ranges:")
        for rng, tol in dd_config.get("price_ranges", {}).items():
            print(f"      {rng}: tolerance {tol}")
        print(f"    Log file:             {dd_config.get('log_file', 'dropped_items.txt')}")
    print()

    finder = RolimonsUpgradeFinder(config)
    finder.run()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("\n" + "=" * 50)
        print("AN ERROR OCCURRED:")
        traceback.print_exc()
        print("=" * 50)
    finally:
        print("\nExecution finished.")
        input("Press Enter to close this window...")