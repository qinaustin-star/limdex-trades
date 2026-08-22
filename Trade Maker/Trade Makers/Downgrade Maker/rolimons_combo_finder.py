#!/usr/bin/env python3
"""
Rolimons Item Combination Finder

A Python program that fetches item data from Rolimons, filters by demand,
and finds all combinations of items whose total value equals specified targets.
"""

import json
import sys
import time
import os
import traceback
from collections import Counter
from itertools import combinations_with_replacement
from typing import Dict, List, Optional, Set, Tuple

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
REQUEST_TIMEOUT = 30
MAX_RETRIES = 3
RETRY_DELAY = 2  # seconds

# Data structure indices from API response
IDX_NAME = 0
IDX_ACRONYM = 1
IDX_RAP = 2
IDX_VALUE = 3
IDX_VALUE_ALT = 4
IDX_DEMAND = 5
IDX_TREND = 6
IDX_PROJECTED = 7
IDX_HYPED = 8
IDX_RARE = 9

# Demand code mapping
DEMAND_CODES = {
    -1: "Unassigned",
    0: "Terrible",
    1: "Low",
    2: "Normal",
    3: "High",
    4: "Amazing"
}


class RolimonsComboFinder:
    """
    Main class for finding item value combinations from Rolimons data.
    """

    def __init__(
        self,
        target_2_items: int,
        target_3_items: int,
        target_4_items: int,
        item_value: int = 0,
        blacklisted_ids: Optional[List[int]] = None,
        whitelisted_ids: Optional[List[int]] = None,
        include_unassigned_demand: bool = False,
        exclude_bundles: bool = True,
        max_item_value: Optional[int] = None,
        drop_detection_config: Optional[dict] = None,
        script_dir: str = "",
        verbose: bool = True
    ):
        """
        Initialize the combo finder.

        Args:
            target_2_items:          Target value for 2-item combinations.
            target_3_items:          Target value for 3-item combinations.
            target_4_items:          Target value for 4-item combinations.
            item_value:              Value of the item being downgraded.
            blacklisted_ids:         Item IDs to exclude (ignored if whitelist active).
            whitelisted_ids:         If provided, only these IDs are used.
            include_unassigned_demand: Include items with unassigned demand.
            exclude_bundles:         If True, bundle items are excluded from results.
            max_item_value:          If set, items with value above this are excluded from combos.
            drop_detection_config:   The 'drop_detection' block from config.json.
                                     Pass None or omit to disable drop detection.
            script_dir:              Absolute path to the script's directory.
            verbose:                 Print progress information.
        """
        self.targets = {
            2: target_2_items,
            3: target_3_items,
            4: target_4_items
        }
        self.item_value = item_value
        self.blacklisted_ids: Set[int] = set(blacklisted_ids or [])
        self.whitelisted_ids: Optional[Set[int]] = set(whitelisted_ids) if whitelisted_ids else None
        self.include_unassigned_demand = include_unassigned_demand
        self.exclude_bundles = exclude_bundles
        self.max_item_value = max_item_value
        self.drop_detection_config = drop_detection_config or {}
        self.script_dir = script_dir
        self.verbose = verbose

        self.items: Dict[int, dict] = {}
        self.results: List[Tuple[int, List[int]]] = []

    def log(self, message: str) -> None:
        """Print message if verbose mode is enabled."""
        if self.verbose:
            print(message)

    def fetch_items(self) -> bool:
        """
        Fetch item data from Rolimons API.

        Returns:
            True if successful, False otherwise.
        """
        self.log("Fetching item data from Rolimons API...")

        for attempt in range(MAX_RETRIES):
            try:
                response = requests.get(
                    ROLIMONS_API_URL,
                    timeout=REQUEST_TIMEOUT,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
                    }
                )
                response.raise_for_status()

                data = response.json()

                if not data.get("success"):
                    self.log("Error: API returned unsuccessful response")
                    return False

                raw_assets = data.get("assets", {})
                raw_bundles = data.get("bundles", {})

                if self.exclude_bundles:
                    raw_items = dict(raw_assets)
                    self.log(f"Retrieved {len(raw_assets)} assets from API (Bundles excluded: {len(raw_bundles)})")
                else:
                    raw_items = {}
                    raw_items.update(raw_assets)
                    raw_items.update(raw_bundles)
                    self.log(f"Retrieved {len(raw_items)} items from API (Assets: {len(raw_assets)}, Bundles: {len(raw_bundles)})")

                for item_id_str, item_data in raw_items.items():
                    try:
                        item_id = int(item_id_str)
                        value = item_data[IDX_VALUE] if item_data[IDX_VALUE] != -1 else item_data[IDX_RAP]

                        if value is None or value <= 0:
                            continue

                        self.items[item_id] = {
                            "id": item_id,
                            "name": item_data[IDX_NAME],
                            "acronym": item_data[IDX_ACRONYM],
                            "rap": item_data[IDX_RAP],
                            "value": value,
                            "demand": item_data[IDX_DEMAND],
                            "is_valued": (item_data[IDX_VALUE] != -1),
                            "is_projected": (item_data[IDX_PROJECTED] == 1)
                        }
                    except (IndexError, ValueError, TypeError):
                        continue

                self.log(f"Parsed {len(self.items)} valid items")
                return True

            except requests.exceptions.Timeout:
                self.log(f"Request timeout (attempt {attempt + 1}/{MAX_RETRIES})")
            except requests.exceptions.RequestException as e:
                self.log(f"Network error: {e} (attempt {attempt + 1}/{MAX_RETRIES})")
            except json.JSONDecodeError:
                self.log(f"Invalid JSON response (attempt {attempt + 1}/{MAX_RETRIES})")

            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_DELAY)

        self.log("Failed to fetch item data after all retries")
        return False

    def filter_items(self) -> Dict[int, dict]:
        """
        Filter items based on demand, value constraints, blacklist and whitelist.

        If whitelisted_ids is provided and non-empty, only those IDs are used.

        Returns:
            Dictionary of filtered items.
        """
        max_target = max(self.targets.values())
        filtered = {}

        excluded_demand = 0
        excluded_value = 0
        excluded_blacklist = 0
        excluded_not_whitelisted = 0
        excluded_max_item_value = 0

        use_whitelist = self.whitelisted_ids is not None and len(self.whitelisted_ids) > 0

        for item_id, item in self.items.items():
            if use_whitelist:
                if item_id not in self.whitelisted_ids:
                    excluded_not_whitelisted += 1
                    continue
            else:
                if item_id in self.blacklisted_ids:
                    excluded_blacklist += 1
                    continue

            if not self.include_unassigned_demand and item["demand"] == -1:
                excluded_demand += 1
                continue

            if item["value"] > max_target:
                excluded_value += 1
                continue

            if self.max_item_value is not None and item["value"] > self.max_item_value:
                excluded_max_item_value += 1
                continue

            filtered[item_id] = item

        self.log(f"Filtered items: {len(filtered)} remaining")
        if use_whitelist:
            self.log(f"  - Using whitelist mode: {len(self.whitelisted_ids)} whitelisted IDs")
            self.log(f"  - Excluded {excluded_not_whitelisted} items not in whitelist")
        else:
            self.log(f"  - Excluded {excluded_blacklist} blacklisted items")
        self.log(f"  - Excluded {excluded_demand} items with unassigned demand")
        self.log(f"  - Excluded {excluded_value} items with value > {max_target}")
        if self.max_item_value is not None:
            self.log(f"  - Excluded {excluded_max_item_value} items with value > max_item_value ({self.max_item_value:,})")

        return filtered

    def apply_drop_detection(self, filtered: Dict[int, dict]) -> Dict[int, dict]:
        """
        Run the drop detection filter on the already-filtered item pool.
        This step runs AFTER blacklist/whitelist filtering and BEFORE
        combination generation.

        Args:
            filtered: Dict of items that passed the main filter step.

        Returns:
            Further filtered dict with drop candidates removed.
        """
        if not DROP_DETECTION_AVAILABLE:
            self.log("Drop detection module not found. Skipping.")
            return filtered

        if not self.drop_detection_config.get("enabled", False):
            self.log("Drop detection is disabled in config. Skipping.")
            return filtered

        return apply_drop_detection(
            items=filtered,
            dd_config=self.drop_detection_config,
            already_blacklisted=self.blacklisted_ids,
            script_dir=self.script_dir
        )

    def find_combinations(self, filtered_items: Dict[int, dict]) -> None:
        """
        Find all combinations of 2, 3, and 4 items matching their respective targets.

        Args:
            filtered_items: Dictionary of filtered items to search through.
        """
        self.results = []

        sorted_items = sorted(
            filtered_items.values(),
            key=lambda x: (x["value"], x["id"])
        )

        for combo_size in [2, 3, 4]:
            target = self.targets[combo_size]
            self.log(f"\nSearching for {combo_size}-item combinations with target value {target}...")

            eligible_items = [
                item for item in sorted_items
                if item["value"] <= target
            ]

            if not eligible_items:
                self.log(f"  No eligible items for {combo_size}-item combinations")
                continue

            self.log(f"  Checking {len(eligible_items)} eligible items...")

            combo_count = 0
            combos = combinations_with_replacement(eligible_items, combo_size)

            if tqdm:
                from math import comb
                n = len(eligible_items)
                total = comb(n + combo_size - 1, combo_size)
                combos = tqdm(combos, total=total, desc=f"  {combo_size}-item combos",
                              disable=not self.verbose)

            for combo in combos:
                total_value = sum(item["value"] for item in combo)

                if total_value == target:
                    item_ids = sorted([item["id"] for item in combo])
                    total_items = len(item_ids)
                    avg_demand = sum(item["demand"] for item in combo) / total_items
                    give_rap = sum(item.get("rap", 0) for item in combo)
                    give_value = sum(item["value"] for item in combo)
                    self.results.append((total_items, item_ids, avg_demand, give_rap, give_value))
                    combo_count += 1

            self.log(f"  Found {combo_count} matching {combo_size}-item combinations")

    def format_combination(self, item_ids: List[int]) -> str:
        """
        Format a combination as a string.

        Format: "item_id_1 x count_1, item_id_2, ..."
        """
        counts = Counter(item_ids)
        parts = []
        for item_id in sorted(counts.keys()):
            count = counts[item_id]
            if count > 1:
                parts.append(f"{item_id} x {count}")
            else:
                parts.append(str(item_id))
        return ", ".join(parts)

    def get_formatted_results(self) -> List[str]:
        """Get all results as formatted strings sorted by item count then avg demand."""
        formatted = []
        sorted_results = sorted(self.results, key=lambda x: (x[0], -x[2]))
        for total_items, item_ids, avg_demand, give_rap, give_value in sorted_results:
            formatted.append(self.format_combination(item_ids))
        return formatted

    def export_ids_txt(self, filename: str) -> None:
        """Export results to a text file with IDs only."""
        lines = []
        for total_items, item_ids, avg_demand, give_rap, give_value in sorted(
            self.results, key=lambda x: (x[0], -x[2])
        ):
            lines.append(self.format_combination(item_ids))

        with open(filename, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

        self.log(f"Exported {len(self.results)} combinations (IDs) to {filename}")

    def export_names_txt(self, filename: str) -> None:
        """Export results to a text file with formatted trade descriptions."""
        lines = []

        for total_items, item_ids, avg_demand, give_rap, give_value in sorted(
            self.results, key=lambda x: (x[0], -x[2])
        ):
            counts = Counter(item_ids)
            parts = []
            for item_id in sorted(counts.keys()):
                item = self.items.get(item_id, {})
                name = item.get("name", "Unknown")
                count = counts[item_id]
                if count > 1:
                    parts.append(f"{name} x {count}")
                else:
                    parts.append(name)

            give_names_str = ", ".join(parts)

            if self.item_value > 0:
                overpay_pct = ((give_value - self.item_value) / self.item_value) * 100
            else:
                overpay_pct = 0.0

            line = (
                f"Give: {give_names_str} ({give_value:,}) | "
                f"Overpay: {overpay_pct:.2f}% | "
                f"AvgDemand: {avg_demand:.2f} | "
                f"RAP: {give_rap:,}"
            )
            lines.append(line)

        with open(filename, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

        self.log(f"Exported {len(self.results)} combinations (names) to {filename}")

    def run(self) -> List[str]:
        """
        Execute the combo finding process.

        Pipeline:
            1. fetch_items()         — Pull all items from Rolimons API.
            2. filter_items()        — Apply blacklist/whitelist/demand/value filters.
            3. apply_drop_detection()— Remove items flagged as likely to drop.
            4. find_combinations()   — Generate matching combos.

        Returns:
            List of formatted combination strings.
        """
        # Step 1: Fetch
        if not self.fetch_items():
            return []

        # Step 2: Filter (blacklist/whitelist/demand/value)
        filtered = self.filter_items()
        if not filtered:
            self.log("No items remaining after filtering")
            return []

        # Step 3: Drop detection (after blacklist filtering, before combinations)
        filtered = self.apply_drop_detection(filtered)
        if not filtered:
            self.log("No items remaining after drop detection")
            return []

        # Step 4: Find combinations
        self.find_combinations(filtered)

        return self.get_formatted_results()


# ---------------------------------------------------------------------------
# Config Loading
# ---------------------------------------------------------------------------

def load_config(config_path: str = None) -> dict:
    """
    Load configuration from config.json.

    Args:
        config_path: Path to config file. Defaults to config.json in script directory.

    Returns:
        Configuration dictionary, or None on failure.
    """
    if config_path is None:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        config_path = os.path.join(script_dir, "config.json")

    if not os.path.exists(config_path):
        print(f"Error: Config file not found at {config_path}")
        print("Creating default config.json...")

        default_config = {
            "Item_Value": 0,
            "targets": {
                "2_items": 24000,
                "3_items": 24000,
                "4_items": 32000
            },
            "blacklisted_ids": [],
            "whitelisted_ids": [],
            "include_unassigned_demand": False,
            "exclude_bundles": True,
            "max_item_value": None,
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
                "ids_file": "results_ids.txt",
                "names_file": "results_names.txt"
            }
        }

        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(default_config, f, indent=4)

        print(f"Created {config_path} with default values. Please edit and run again.")
        return None

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        print(f"Error: Invalid JSON in config file: {e}")
        return None
    except Exception as e:
        print(f"Error reading config file: {e}")
        return None


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    """Main entry point — loads settings from config.json."""
    script_dir = os.path.dirname(os.path.abspath(__file__))

    print("=" * 60)
    print("  Rolimons Item Combination Finder")
    print("=" * 60)

    config = load_config()
    if config is None:
        return 1

    # Parse core config
    item_value    = config.get("Item_Value", 0)
    target_2      = config.get("targets", {}).get("2_items")
    target_3      = config.get("targets", {}).get("3_items")
    target_4      = config.get("targets", {}).get("4_items")
    blacklist     = config.get("blacklisted_ids", [])
    whitelist     = config.get("whitelisted_ids", [])
    include_unass = config.get("include_unassigned_demand", False)
    exclude_bundles = config.get("exclude_bundles", True)
    max_item_value = config.get("max_item_value", None)

    # Parse drop detection config
    dd_config = config.get("drop_detection", {})
    dd_enabled = dd_config.get("enabled", False)

    # Parse export config
    export_cfg = config.get("export", {})
    ids_file   = export_cfg.get("ids_file", "results_ids.txt")
    names_file = export_cfg.get("names_file", "results_names.txt")

    # Print config summary
    print(f"\nConfiguration:")
    print(f"  Item Value:               {item_value:,}")
    print(f"  Target values:")
    print(f"    2 items:                {target_2}")
    print(f"    3 items:                {target_3}")
    print(f"    4 items:                {target_4}")
    print(f"  Blacklisted IDs:          {len(blacklist)}")
    print(f"  Whitelisted IDs:          {whitelist if whitelist else 'None'}")
    if whitelist:
        print(f"  → Whitelist mode ACTIVE: Only using whitelisted IDs (blacklist ignored)")
    print(f"  Include unassigned demand:{include_unass}")
    print(f"  Exclude Bundles:          {'YES' if exclude_bundles else 'NO'}")
    print(f"  Max Item Value:           {f'{max_item_value:,}' if max_item_value is not None else 'No limit'}")
    print(f"  Drop Detection:           {'ENABLED' if dd_enabled else 'DISABLED'}")
    if dd_enabled:
        print(f"    Max value threshold:    {dd_config.get('max_value_threshold', 100000):,}")
        print(f"    Drop whitelist IDs:     {len(dd_config.get('drop_whitelist', []))}")
        print(f"    Price ranges:")
        for rng, tol in dd_config.get("price_ranges", {}).items():
            print(f"      {rng}: tolerance {tol}")
        print(f"    Log file:               {dd_config.get('log_file', 'dropped_items.txt')}")
    print(f"  Export IDs:               {ids_file if ids_file else 'Disabled'}")
    print(f"  Export Names:             {names_file if names_file else 'Disabled'}")
    print()

    finder = RolimonsComboFinder(
        target_2_items=target_2,
        target_3_items=target_3,
        target_4_items=target_4,
        item_value=item_value,
        blacklisted_ids=blacklist,
        whitelisted_ids=whitelist if whitelist else None,
        include_unassigned_demand=include_unass,
        exclude_bundles=exclude_bundles,
        max_item_value=max_item_value,
        drop_detection_config=dd_config,
        script_dir=script_dir,
        verbose=True
    )

    results = finder.run()

    # Export results
    if ids_file:
        ids_path = os.path.join(script_dir, ids_file) if not os.path.isabs(ids_file) else ids_file
        finder.export_ids_txt(ids_path)

    if names_file:
        names_path = os.path.join(script_dir, names_file) if not os.path.isabs(names_file) else names_file
        finder.export_names_txt(names_path)

    # Print results to console
    if results:
        print(f"\n{'=' * 60}")
        print(f"RESULTS: {len(results)} combinations found")
        print(f"{'=' * 60}\n")
        for combo in results:
            print(combo)
    else:
        print("\nNo matching combinations found.")

    return 0 if results else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print("\n" + "=" * 50)
        print("AN ERROR OCCURRED:")
        traceback.print_exc()
        print("=" * 50)
        sys.exit(1)
    finally:
        print("\nExecution finished.")
        input("Press Enter to close this window...")