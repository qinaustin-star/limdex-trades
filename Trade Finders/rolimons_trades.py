import asyncio
import aiohttp
from typing import List, Dict, Optional
from datetime import datetime, timezone
from collections import defaultdict
from bs4 import BeautifulSoup
import sys
import os

# Add local library path
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "rolimons-wrapper-main"))

# Import from the rolimons wrapper
from rolimons import item_info, user_info, helpers
from rolimons.models.item import ItemDetails, BCCopyData
from rolimons.models.user import PlayerInfo, ScannedPlayerAsset


class RecentTradeTracker:
    """Track recent trades for a specific item by analyzing UAID ownership changes"""
    
    def __init__(self):
        self.session: Optional[aiohttp.ClientSession] = None
    
    async def __aenter__(self):
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
        }
        cookies = {
            "_roliverification": "REDACTED_CREDENTIAL"
        }
        self.session = aiohttp.ClientSession(headers=headers, cookies=cookies)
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
    
    async def get_previous_owner(self, uaid: int) -> Optional[tuple[int, str]]:
        """
        Fetch UAID history to find the previous owner by parsing HTML.
        Returns (previous_owner_id, previous_owner_name) or None.
        """
        from bs4 import BeautifulSoup
        import re
        
        url = f"https://www.rolimons.com/uaid/{uaid}"
        try:
            async with self.session.get(url) as response:
                if response.status != 200:
                    print(f"Failed to fetch UAID {uaid}: Status {response.status}")
                    return None
                    
                text = await response.text()
                soup = BeautifulSoup(text, 'html.parser')
                
                # Find all ownership cards
                cards = soup.find_all('div', class_='card')
                
                # Filter cards that contain player links (exclude "Hidden or Deleted")
                owner_cards = []
                for card in cards:
                    # Look for the player link in the card
                    player_link = card.find('a', href=re.compile(r'/player/\d+'))
                    if player_link:
                        owner_cards.append(card)
                
                print(f"  Found {len(owner_cards)} ownership records for UAID {uaid}")
                
                # We need at least 2 entries (current owner + previous owner)
                if len(owner_cards) < 2:
                    print(f"  Not enough ownership records to determine previous owner")
                    return None
                
                # The first card is the current owner, second card is the previous owner
                prev_card = owner_cards[1]
                prev_link = prev_card.find('a', href=re.compile(r'/player/\d+'))
                
                if prev_link:
                    prev_name = prev_link.get('title', prev_link.text.strip())
                    href = prev_link.get('href', '')
                    
                    # Extract user ID from href (format: /player/USER_ID)
                    user_id_match = re.search(r'/player/(\d+)', href)
                    if user_id_match:
                        prev_id = int(user_id_match.group(1))
                        print(f"  Found previous owner: {prev_name} (ID: {prev_id})")
                        return prev_id, prev_name
                    else:
                        print(f"  Could not extract user ID from href: {href}")
                else:
                    print(f"  Previous owner card found but no player link")
                
        except Exception as e:
            print(f"Error fetching UAID history for {uaid}: {e}")
            import traceback
            traceback.print_exc()
            
        return None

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
        Find what items were traded by checking the previous owner's inventory and
        verifying the ownership history of those items.
        """
        try:
            previous_owner_info: PlayerInfo = await user_info(
                str(previous_owner_id),
                session=self.session
            )

            if not previous_owner_info.scanned_player_assets:
                return None

            time_threshold = 300  # 5 minutes
            confirmed_traded_items = []

            for scanned_item_id, asset_lists in previous_owner_info.scanned_player_assets.items():
                if scanned_item_id == item_id:
                    continue

                for asset_list in asset_lists:
                    for asset in asset_list:
                        time_diff = abs(asset.created - transfer_time)
                        if time_diff < time_threshold:
                            # Verify the previous owner of this item is the current_owner_id
                            item_prev_owner_data = await self.get_previous_owner(asset.uaid)
                            if item_prev_owner_data and item_prev_owner_data[0] == current_owner_id:
                                confirmed_traded_items.append({
                                    'item_id': scanned_item_id,
                                    'uaid': asset.uaid,
                                    'serial': asset.serial,
                                    'created': asset.created,
                                    'time_diff': time_diff
                                })
                                # Limit to 4 items to avoid excessive checks
                                if len(confirmed_traded_items) >= 4:
                                    break
                    if len(confirmed_traded_items) >= 4:
                        break
                if len(confirmed_traded_items) >= 4:
                    break

            if confirmed_traded_items:
                confirmed_traded_items.sort(key=lambda x: x['time_diff'])
                return {
                    'traded_items': confirmed_traded_items,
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
            
            # Normalize timestamp to seconds if it looks like milliseconds
            transfer_timestamp = copy.bc_updated
            if transfer_timestamp > 32503680000:
                transfer_timestamp = transfer_timestamp / 1000

            # Find previous owner from UAID history
            print(f"Fetching history for UAID {copy.bc_uaid}...")
            previous_owner_data = await self.get_previous_owner(copy.bc_uaid)
            
            previous_owner_id = None
            previous_owner_name = None
            
            if previous_owner_data:
                previous_owner_id, previous_owner_name = previous_owner_data
                
            trade_info = {
                'uaid': copy.bc_uaid,
                'serial': copy.bc_serial,
                'current_owner_id': copy.owner_id,
                'current_owner_name': copy.owner_name,
                'previous_owner_id': previous_owner_id,
                'previous_owner_name': previous_owner_name,
                'transfer_timestamp': transfer_timestamp,
                'quantity_owned': copy.quantity,
                'potentially_traded': None
            }
            
            # Try to find what was traded (what Current Owner GAVE to Previous Owner)
            if previous_owner_id:
                trade_details = await self.find_trade_details(
                    copy.owner_id,      # Current owner of the main item
                    previous_owner_id,  # Search Previous Owner's inventory
                    item_id,
                    int(transfer_timestamp)
                )
                trade_info['potentially_traded'] = trade_details
            
            trades.append(trade_info)
            processed += 1
            
            # Rate limiting
            await asyncio.sleep(1.0)  # Increased delay for UAID fetching
        
        return trades
    
    def display_trades(self, trades: List[Dict]):
        """Display trades in a formatted, readable way"""
        
        for i, trade in enumerate(trades, 1):
            print(f"\nTrade #{i}")
            print("-" * 80)
            serial_display = f"#{trade['serial']}" if trade['serial'] else "N/A"
            print(f"  Serial Number: {serial_display}")
            print(f"  UAID: {trade['uaid']}")
            print(f"  Current Owner: {trade['current_owner_name']} (ID: {trade['current_owner_id']})")
            
            if trade.get('previous_owner_name'):
                print(f"  Previous Owner: {trade['previous_owner_name']} (ID: {trade['previous_owner_id']})")
            else:
                print(f"  Previous Owner: Unknown")
            
            if trade['quantity_owned'] > 1:
                print(f"  Owner has {trade['quantity_owned']} copies")
            
            # Format timestamp
            try:
                dt = datetime.fromtimestamp(trade['transfer_timestamp'], tz=timezone.utc)
                print(f"  Last Updated: {dt.strftime('%Y-%m-%d %H:%M:%S')} (UTC)")
            except (OSError, ValueError):
                print(f"  Last Updated: Invalid timestamp ({trade['transfer_timestamp']})")
            
            # Show potentially traded items
            if trade['potentially_traded'] and trade['potentially_traded']['traded_items']:
                print(f"\n  Items Given by Current Owner (Found in Previous Owner's Inventory):")
                for item in trade['potentially_traded']['traded_items']:
                    time_diff = item['time_diff']
                    print(f"    - Item ID: {item['item_id']}, "
                          f"Serial: #{item['serial'] if item['serial'] else 'N/A'}, "
                          f"Time Diff: {time_diff}s")
            
            print("=" * 80)


async def main():
    # ============================================================================
    # CONFIGURATION
    # ============================================================================
    
    ITEM_ID = "1016144971"  # Example: Valkyrie Helm (1365767)
    NUM_TRADES = 10      # Number of recent trades to show
    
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
