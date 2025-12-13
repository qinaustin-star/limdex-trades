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
        self.results: List[Tuple[int, List[int]]] = []  # (combo_size, [item_ids])
    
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
                    self.results.append((combo_size, item_ids))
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
        
        # Sort results: by combo size first, then by item IDs
        sorted_results = sorted(self.results, key=lambda x: (x[0], x[1]))
        
        for combo_size, item_ids in sorted_results:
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
            writer.writerow(["combo_size", "item_ids", "formatted", "total_value", "item_names"])
            
            for combo_size, item_ids in sorted(self.results, key=lambda x: (x[0], x[1])):
                formatted = self.format_combination(item_ids)
                total_value = self.targets[combo_size]
                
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
                    combo_size,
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
        
        for combo_size, item_ids in sorted(self.results, key=lambda x: (x[0], x[1])):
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
                "combo_size": combo_size,
                "formatted": self.format_combination(item_ids),
                "total_value": self.targets[combo_size],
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


def main():
    """Main entry point with CLI argument parsing."""
    parser = argparse.ArgumentParser(
        description="Find Rolimons item combinations matching target values",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python rolimons_combo_finder.py --target2 24000 --target3 24000 --target4 32000
  python rolimons_combo_finder.py --target2 10000 --target3 15000 --target4 20000 --blacklist 123456 789012
  python rolimons_combo_finder.py --target2 24000 --target3 24000 --target4 32000 --export-csv results.csv --export-json results.json
        """
    )
    
    parser.add_argument(
        "--target2", "-t2",
        type=int,
        required=True,
        help="Target value for 2-item combinations"
    )
    parser.add_argument(
        "--target3", "-t3",
        type=int,
        required=True,
        help="Target value for 3-item combinations"
    )
    parser.add_argument(
        "--target4", "-t4",
        type=int,
        required=True,
        help="Target value for 4-item combinations"
    )
    parser.add_argument(
        "--blacklist", "-b",
        type=int,
        nargs="+",
        default=[],
        help="Item IDs to exclude from combinations"
    )
    parser.add_argument(
        "--include-unassigned",
        action="store_true",
        help="Include items with unassigned demand (excluded by default)"
    )
    parser.add_argument(
        "--export-csv",
        type=str,
        metavar="FILE",
        help="Export results to CSV file"
    )
    parser.add_argument(
        "--export-json",
        type=str,
        metavar="FILE",
        help="Export results to JSON file"
    )
    parser.add_argument(
        "--quiet", "-q",
        action="store_true",
        help="Suppress progress output (only show results)"
    )
    
    args = parser.parse_args()
    
    # Create finder instance
    finder = RolimonsComboFinder(
        target_2_items=args.target2,
        target_3_items=args.target3,
        target_4_items=args.target4,
        blacklisted_ids=args.blacklist,
        include_unassigned_demand=args.include_unassigned,
        verbose=not args.quiet
    )
    
    # Run the finder
    results = finder.run()
    
    # Export if requested
    if args.export_csv:
        finder.export_csv(args.export_csv)
    
    if args.export_json:
        finder.export_json(args.export_json)
    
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
