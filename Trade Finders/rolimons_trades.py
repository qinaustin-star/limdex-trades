import asyncio
import aiohttp
from typing import List, Dict, Optional
from datetime import datetime
from collections import defaultdict
import sys
import os

# Add local library path
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "rolimons-wrapper-main"))

# Import from the rolimons wrapper
from rolimons import item_info, user_info
from rolimons.models.item import ItemDetails, BCCopyData
from rolimons.models.user import PlayerInfo, ScannedPlayerAsset


class RecentTradeTracker:
    """Track recent trades for a specific item by analyzing UAID ownership changes"""
    
    def __init__(self):
        self.session: Optional[aiohttp.ClientSession] = None
    
    async def __aenter__(self):
        self.session = aiohttp.ClientSession()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.session:
            await self.session.close()
    
    async def get_item_copies(self, item_id: str) -> tuple[ItemDetails, List['BCCopyData']]:
        """Get item details and BC copies only"""
        details: ItemDetails = await item_info(item_id, session=self.session)
        
        if not details.bc_copies_data:
            return details, []
        
        # Sort by most recently updated
        sorted_copies = sorted(
            details.bc_copies_data,
            key=lambda x: x.bc_updated,
            reverse=True
        )
        
        return details, sorted_copies
    
    async def get_user_assets(self, user_id: str, item_id: str) -> List[ScannedPlayerAsset]:
        """Get a user's assets for a specific item"""
        try:
            player_info: PlayerInfo = await user_info(str(user_id), session=self.session)
            
            if not player_info.scanned_player_assets:
                return []
            
            # Get assets for the specific item
            if item_id in player_info.scanned_player_assets:
                # Flatten the nested list structure
                assets = []
                for asset_list in player_info.scanned_player_assets[item_id]:
                    assets.extend(asset_list)
                return assets
            
            return []
        except Exception as e:
            print(f"Error fetching user {user_id} assets: {e}")
            return []
    
    async def find_trade_details(
        self, 
        current_owner_id: int, 
        previous_owner_id: int,
        item_id: str,
        transfer_time: int
    ) -> Optional[Dict]:
        """
        Find what items were traded by comparing inventories around the transfer time.
        
        Logic:
        1. Get the current owner's scanned assets
        2. Look for items they received around the same time as the target item (max 4 items)
        3. These are likely what they gave in the trade
        
        Note: Roblox trades allow maximum 4 items per side
        """
        
        try:
            # Get current owner's full inventory
            current_owner_info: PlayerInfo = await user_info(
                str(current_owner_id), 
                session=self.session
            )
            
            if not current_owner_info.scanned_player_assets:
                return None
            
            # Find assets acquired around the same time (within 5 minutes)
            time_threshold = 300  # 5 minutes
            potentially_traded_items = []
            
            for scanned_item_id, asset_lists in current_owner_info.scanned_player_assets.items():
                if scanned_item_id == item_id:
                    continue  # Skip the item we're tracking
                
                for asset_list in asset_lists:
                    for asset in asset_list:
                        time_diff = abs(asset.created - transfer_time)
                        if time_diff < time_threshold:
                            potentially_traded_items.append({
                                'item_id': scanned_item_id,
                                'uaid': asset.uaid,
                                'serial': asset.serial,
                                'created': asset.created,
                                'time_diff': time_diff
                            })
            
            if potentially_traded_items:
                # Sort by closest time match and limit to 4 items (max trade size)
                potentially_traded_items.sort(key=lambda x: x['time_diff'])
                return {
                    'traded_items': potentially_traded_items[:4],  # Max 4 items per side
                    'transfer_time': transfer_time
                }
            
            return None
            
        except Exception as e:
            print(f"Error finding trade details: {e}")
            return None
    
    async def track_recent_trades(self, item_id: str, num_trades: int = 10) -> List[Dict]:
        """
        Track recent trades by analyzing ownership changes in BC UAIDs.
        
        Returns a list of trade information including:
        - UAID and serial number
        - Current owner
        - Previous owner (if detectable and not hidden/deleted)
        - Transfer timestamp
        - Potentially traded items (max 4 per trade)
        """
        
        print(f"Fetching item data for ID: {item_id}...")
        item_details, copies = await self.get_item_copies(item_id)
        
        print(f"Item: {item_details.item_name}")
        print(f"Total BC copies found: {len(copies)}")
        print(f"Tracking {min(num_trades, len(copies))} most recent transfers...\n")
        print("=" * 80)
        
        trades = []
        processed = 0
        
        # Track ownership to find previous owners
        # We'll compare timestamps to infer trades
        for i, copy in enumerate(copies[:num_trades * 2]):  # Process extra to ensure we get enough
            if processed >= num_trades:
                break
            
            # Skip if owner is hidden or deleted (check for None or empty name)
            if not copy.owner_name or copy.owner_name.strip() == "":
                print(f"Skipping UAID {copy.bc_uaid} - Owner is hidden/deleted")
                continue
            
            # Try to find what this owner might have traded
            # by looking at other copies that changed hands around the same time
            previous_owner_id = None
            
            # Look for other BC copies with similar timestamps to infer trade patterns
            for other_copy in copies:
                if other_copy.bc_uaid != copy.bc_uaid:
                    time_diff = abs(other_copy.bc_updated - copy.bc_updated)
                    if time_diff < 300 and other_copy.owner_id != copy.owner_id:
                        # Skip if previous owner is hidden/deleted
                        if other_copy.owner_name and other_copy.owner_name.strip() != "":
                            # Potential trade partner
                            previous_owner_id = other_copy.owner_id
                            break
            
            trade_info = {
                'uaid': copy.bc_uaid,
                'serial': copy.bc_serial,
                'current_owner_id': copy.owner_id,
                'current_owner_name': copy.owner_name,
                'previous_owner_id': previous_owner_id,
                'transfer_timestamp': copy.bc_updated,
                'quantity_owned': copy.quantity,
                'potentially_traded': None
            }
            
            # Try to find what was traded (this is the expensive part)
            if previous_owner_id and i < num_trades:  # Only check for requested number
                trade_details = await self.find_trade_details(
                    copy.owner_id,
                    previous_owner_id,
                    item_id,
                    copy.bc_updated
                )
                trade_info['potentially_traded'] = trade_details
            
            trades.append(trade_info)
            processed += 1
            
            # Rate limiting
            await asyncio.sleep(0.3)
        
        return trades
    
    def display_trades(self, trades: List[Dict]):
        """Display trades in a formatted, readable way"""
        
        for i, trade in enumerate(trades, 1):
            print(f"\nTrade #{i}")
            print("-" * 80)
            print(f"  Serial Number: #{trade['serial']}")
            print(f"  UAID: {trade['uaid']}")
            print(f"  Current Owner: {trade['current_owner_name']} (ID: {trade['current_owner_id']})")
            
            if trade['quantity_owned'] > 1:
                print(f"  Owner has {trade['quantity_owned']} copies")
            
            # Format timestamp
            dt = datetime.fromtimestamp(trade['transfer_timestamp'])
            print(f"  Last Updated: {dt.strftime('%Y-%m-%d %H:%M:%S')}")
            
            # Show potentially traded items (max 4 per side in Roblox trades)
            if trade['potentially_traded'] and trade['potentially_traded']['traded_items']:
                print(f"\n  Potentially Traded Items (max 4 items per side):")
                for item in trade['potentially_traded']['traded_items']:
                    time_diff = item['time_diff']
                    print(f"    - Item ID: {item['item_id']}, "
                          f"Serial: #{item['serial']}, "
                          f"Time Diff: {time_diff}s")
            
            print("=" * 80)


async def main():
    # ============================================================================
    # CONFIGURATION
    # ============================================================================
    
    ITEM_ID = "102611803"  # Example: Valkyrie Helm - replace with your item ID
    NUM_TRADES = 10        # Number of recent trades to show
    
    # ============================================================================
    
    async with RecentTradeTracker() as tracker:
        # Track recent trades
        trades = await tracker.track_recent_trades(ITEM_ID, NUM_TRADES)
        
        # Display results
        print("\n")
        print("=" * 80)
        print(f"RECENT TRADES SUMMARY")
        print("=" * 80)
        tracker.display_trades(trades)
        
        print(f"\n\nTotal trades tracked: {len(trades)}")


if __name__ == "__main__":
    asyncio.run(main())
