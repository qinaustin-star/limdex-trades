#!/usr/bin/env python3
"""
Rolimons Item Combination Finder

A Python program that fetches item data from Rolimons, filters by demand,
and finds all combinations of items whose total value equals specified targets.
"""

import argparse
import csv
import json
import sys
import time
from collections import Counter
from itertools import combinations_with_replacement
from typing import Dict, List, Optional, Set, Tuple

try:
    import requests
except ImportError:
    print("Error: 'requests' library not found. Install with: pip install requests")
    sys.exit(1)

try:
    from tqdm import tqdm
except ImportError:
    # Fallback if tqdm not installed
    tqdm = None
    print("Note: 'tqdm' not installed. Progress bars disabled. Install with: pip install tqdm")


# API Configuration
ROLIMONS_API_URL = "https://www.rolimons.com/itemapi/itemdetails"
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
        blacklisted_ids: Optional[List[int]] = None,
        include_unassigned_demand: bool = False,
        verbose: bool = True
    ):
        """
        Initialize the combo finder.
        
        Args:
            target_2_items: Target value for 2-item combinations
            target_3_items: Target value for 3-item combinations
            target_4_items: Target value for 4-item combinations
            blacklisted_ids: List of item IDs to exclude from combinations
            include_unassigned_demand: If True, include items with unassigned demand
            verbose: If True, print progress information
        """
        self.targets = {
            2: target_2_items,
            3: target_3_items,
            4: target_4_items
        }
        self.blacklisted_ids: Set[int] = set(blacklisted_ids or [])
        self.include_unassigned_demand = include_unassigned_demand
        self.verbose = verbose
        
        self.items: Dict[int, dict] = {}  # item_id -> item data
        self.results: List[Tuple[int, List[int]]] = []  # (total_items, [item_ids])
    
    def log(self, message: str) -> None:
        """Print message if verbose mode is enabled."""
        if self.verbose:
            print(message)
    
    def fetch_items(self) -> bool:
        """
        Fetch item data from Rolimons API.
        
        Returns:
            True if successful, False otherwise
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
                
                raw_items = data.get("items", {})
                self.log(f"Retrieved {len(raw_items)} items from API")
                
                # Parse and store items
                for item_id_str, item_data in raw_items.items():
                    try:
                        item_id = int(item_id_str)
                        
                        # Get value (prefer assigned value over RAP)
                        value = item_data[IDX_VALUE] if item_data[IDX_VALUE] != -1 else item_data[IDX_RAP]
                        
                        # Skip items with no valid value
                        if value is None or value <= 0:
                            continue
                        
                        self.items[item_id] = {
                            "id": item_id,
                            "name": item_data[IDX_NAME],
                            "acronym": item_data[IDX_ACRONYM],
                            "rap": item_data[IDX_RAP],
                            "value": value,
                            "demand": item_data[IDX_DEMAND]
                        }
                    except (IndexError, ValueError, TypeError) as e:
                        # Skip malformed item data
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
        Filter items based on demand and value constraints.
        
        Returns:
            Dictionary of filtered items
        """
        max_target = max(self.targets.values())
        filtered = {}
        
        excluded_demand = 0
        excluded_value = 0
        excluded_blacklist = 0
        
        for item_id, item in self.items.items():
            # Check blacklist
            if item_id in self.blacklisted_ids:
                excluded_blacklist += 1
                continue
            
            # Check demand (exclude unassigned unless specified)
            if not self.include_unassigned_demand and item["demand"] == -1:
                excluded_demand += 1
                continue
            
            # Check value (exclude items above max target - they can't be in any combo)
            if item["value"] > max_target:
                excluded_value += 1
                continue
            
            filtered[item_id] = item
        
        self.log(f"Filtered items: {len(filtered)} remaining")
        self.log(f"  - Excluded {excluded_demand} items with unassigned demand")
        self.log(f"  - Excluded {excluded_value} items with value > {max_target}")
        self.log(f"  - Excluded {excluded_blacklist} blacklisted items")
        
        return filtered
    
    def find_combinations(self, filtered_items: Dict[int, dict]) -> None:
        """
        Find all combinations of 2, 3, and 4 items matching their respective targets.
        
        Args:
            filtered_items: Dictionary of filtered items to search through
        """
        self.results = []
        
        # Sort items by value for consistent output
        sorted_items = sorted(
            filtered_items.values(),
            key=lambda x: (x["value"], x["id"])
        )
        
        for combo_size in [2, 3, 4]:
            target = self.targets[combo_size]
            self.log(f"\nSearching for {combo_size}-item combinations with target value {target}...")
            
            # Pre-filter items that could possibly be in a combo of this size
            # Max individual item value = target - (combo_size - 1) * min_value
            # But for simplicity, just use items with value <= target
            eligible_items = [
                item for item in sorted_items
                if item["value"] <= target
            ]
            
            if not eligible_items:
                self.log(f"  No eligible items for {combo_size}-item combinations")
                continue
            
            self.log(f"  Checking {len(eligible_items)} eligible items...")
            
            # Use combinations_with_replacement to allow same item multiple times
            combo_count = 0
            
            # Create iterator for combinations
            combos = combinations_with_replacement(eligible_items, combo_size)
            
            # Wrap with tqdm if available
            if tqdm:
                # Estimate total combinations: C(n+r-1, r) = (n+r-1)! / (r! * (n-1)!)
                from math import comb
                n = len(eligible_items)
                total = comb(n + combo_size - 1, combo_size)
                combos = tqdm(combos, total=total, desc=f"  {combo_size}-item combos", 
                             disable=not self.verbose)
            
            for combo in combos:
                # Calculate total value
                total_value = sum(item["value"] for item in combo)
                
                if total_value == target:
                    # Extract item IDs and sort them
                    item_ids = sorted([item["id"] for item in combo])
                    # Store with TOTAL item count (len of list), not unique item count
                    total_items = len(item_ids)  # This is the TOTAL items, not unique
                    self.results.append((total_items, item_ids))
                    combo_count += 1
            
            self.log(f"  Found {combo_count} matching {combo_size}-item combinations")
    
    def format_combination(self, item_ids: List[int]) -> str:
        """
        Format a combination as a string.
        
        Format: "item_id_1 x count_1, item_id_2 x count_2, ..."
        If an item appears only once, omit the "x 1"
        
        Args:
            item_ids: List of item IDs in the combination
            
        Returns:
            Formatted string
        """
        # Count occurrences of each item
        counts = Counter(item_ids)
        
        # Sort by item ID for consistent output
        parts = []
        for item_id in sorted(counts.keys()):
            count = counts[item_id]
            if count > 1:
                parts.append(f"{item_id} x {count}")
            else:
                parts.append(str(item_id))
        
        return ", ".join(parts)
    
    def get_formatted_results(self) -> List[str]:
        """
        Get all results as formatted strings.
        
        Returns:
            List of formatted combination strings
        """
        formatted = []
        
        # Sort results: by TOTAL item count first (2, 3, 4), then by item IDs
        sorted_results = sorted(self.results, key=lambda x: (x[0], x[1]))
        
        for total_items, item_ids in sorted_results:
            formatted.append(self.format_combination(item_ids))
        
        return formatted
    
    def export_csv(self, filename: str) -> None:
        """
        Export results to a CSV file.
        
        Args:
            filename: Output filename
        """
        with open(filename, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(["total_items", "item_ids", "formatted", "total_value", "item_names"])
            
            for total_items, item_ids in sorted(self.results, key=lambda x: (x[0], x[1])):
                formatted = self.format_combination(item_ids)
                # total_items is len(item_ids) - the TOTAL count, not unique count
                total_value = self.targets[total_items]
                
                # Get item names
                names = []
                counts = Counter(item_ids)
                for item_id in sorted(counts.keys()):
                    item = self.items.get(item_id, {})
                    name = item.get("name", "Unknown")
                    count = counts[item_id]
                    if count > 1:
                        names.append(f"{name} x {count}")
                    else:
                        names.append(name)
                
                writer.writerow([
                    total_items,  # TOTAL item count (len of item_ids list)
                    ";".join(map(str, item_ids)),
                    formatted,
                    total_value,
                    "; ".join(names)
                ])
        
        self.log(f"Exported {len(self.results)} combinations to {filename}")
    
    def export_json(self, filename: str) -> None:
        """
        Export results to a JSON file.
        
        Args:
            filename: Output filename
        """
        export_data = {
            "targets": self.targets,
            "total_combinations": len(self.results),
            "combinations": []
        }
        
        for total_items, item_ids in sorted(self.results, key=lambda x: (x[0], x[1])):
            counts = Counter(item_ids)
            items_detail = []
            
            for item_id in sorted(counts.keys()):
                item = self.items.get(item_id, {})
                items_detail.append({
                    "id": item_id,
                    "name": item.get("name", "Unknown"),
                    "value": item.get("value", 0),
                    "count": counts[item_id]
                })
            
            export_data["combinations"].append({
                "total_items": total_items,  # TOTAL item count (len of item_ids), not unique count
                "unique_items": len(counts),  # Number of unique/different items
                "formatted": self.format_combination(item_ids),
                "total_value": self.targets[total_items],
                "items": items_detail
            })
        
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(export_data, f, indent=2)
        
        self.log(f"Exported {len(self.results)} combinations to {filename}")
    
    def run(self) -> List[str]:
        """
        Execute the combo finding process.
        
        Returns:
            List of formatted combination strings
        """
        # Fetch items
        if not self.fetch_items():
            return []
        
        # Filter items
        filtered = self.filter_items()
        
        if not filtered:
            self.log("No items remaining after filtering")
            return []
        
        # Find combinations
        self.find_combinations(filtered)
        
        # Return formatted results
        return self.get_formatted_results()


def load_config(config_path: str = None) -> dict:
    """
    Load configuration from JSON file.
    
    Args:
        config_path: Path to config file. If None, looks for config.json in same directory.
        
    Returns:
        Configuration dictionary
    """
    import os
    
    if config_path is None:
        # Look for config.json in same directory as script
        script_dir = os.path.dirname(os.path.abspath(__file__))
        config_path = os.path.join(script_dir, "config.json")
    
    if not os.path.exists(config_path):
        print(f"Error: Config file not found at {config_path}")
        print("Creating default config.json...")
        
        default_config = {
            "targets": {
                "2_items": 24000,
                "3_items": 24000,
                "4_items": 32000
            },
            "blacklisted_ids": [],
            "include_unassigned_demand": False,
            "export": {
                "csv_file": "results.csv",
                "json_file": "results.json"
            }
        }
        
        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump(default_config, f, indent=4)
        
        print(f"Created {config_path} with default values. Please edit and run again.")
        return None
    
    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            config = json.load(f)
        return config
    except json.JSONDecodeError as e:
        print(f"Error: Invalid JSON in config file: {e}")
        return None
    except Exception as e:
        print(f"Error reading config file: {e}")
        return None


def main():
    """Main entry point - loads settings from config.json."""
    import os
    
    print("=" * 60)
    print("  Rolimons Item Combination Finder")
    print("=" * 60)
    
    # Load configuration
    config = load_config()
    if config is None:
        return 1
    
    # Extract settings from config
    targets = config.get("targets", {})
    target_2 = targets.get("2_items", 24000)
    target_3 = targets.get("3_items", 24000)
    target_4 = targets.get("4_items", 32000)
    
    blacklist = config.get("blacklisted_ids", [])
    include_unassigned = config.get("include_unassigned_demand", False)
    
    export_settings = config.get("export", {})
    csv_file = export_settings.get("csv_file", "")
    json_file = export_settings.get("json_file", "")
    
    # Print loaded settings
    print(f"\nLoaded settings from config.json:")
    print(f"  Target for 2 items: {target_2:,}")
    print(f"  Target for 3 items: {target_3:,}")
    print(f"  Target for 4 items: {target_4:,}")
    print(f"  Blacklisted IDs: {blacklist if blacklist else 'None'}")
    print(f"  Include unassigned demand: {include_unassigned}")
    print(f"  Export CSV: {csv_file if csv_file else 'Disabled'}")
    print(f"  Export JSON: {json_file if json_file else 'Disabled'}")
    print()
    
    # Create finder instance
    finder = RolimonsComboFinder(
        target_2_items=target_2,
        target_3_items=target_3,
        target_4_items=target_4,
        blacklisted_ids=blacklist,
        include_unassigned_demand=include_unassigned,
        verbose=True
    )
    
    # Run the finder
    results = finder.run()
    
    # Export if configured
    script_dir = os.path.dirname(os.path.abspath(__file__))
    
    if csv_file:
        csv_path = os.path.join(script_dir, csv_file) if not os.path.isabs(csv_file) else csv_file
        finder.export_csv(csv_path)
    
    if json_file:
        json_path = os.path.join(script_dir, json_file) if not os.path.isabs(json_file) else json_file
        finder.export_json(json_path)
    
    # Print results
    if results:
        print(f"\n{'='*60}")
        print(f"RESULTS: {len(results)} combinations found")
        print(f"{'='*60}\n")
        
        for combo in results:
            print(combo)
    else:
        print("\nNo matching combinations found.")
    
    return 0 if results else 1


if __name__ == "__main__":
    sys.exit(main())

