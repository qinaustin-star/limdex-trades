from helpers import pass_session, DBHelper, LRUCache
from trademonitor import helpers
import errors
from trademonitor.data_types import item_types, user_types
from datetime import datetime, timezone, timedelta
from typing import Union, List, Tuple, Optional, Dict

import json
import os
import sys
import aiohttp
import asyncio
import uuid
import time

def console_print(*args, **kwargs):
    """Print to console and immediately flush"""
    print(*args, **kwargs)
    sys.stdout.flush()

class RateLimiter:
    """Rate limiter for API calls"""
    def __init__(self, calls_per_minute: int = 120):
        self.calls_per_minute = calls_per_minute
        self.min_interval = 60.0 / calls_per_minute  # seconds between calls
        self.last_call_time = 0
        self._lock = asyncio.Lock()
    
    async def acquire(self):
        """Wait until we can make another API call"""
        async with self._lock:
            current_time = time.time()
            time_since_last_call = current_time - self.last_call_time
            
            if time_since_last_call < self.min_interval:
                # Need to wait
                wait_time = self.min_interval - time_since_last_call
                await asyncio.sleep(wait_time)
            
            self.last_call_time = time.time()

class Monitor:
    def __init__(self, cache_size: int = 1000):
        self.rolimons_items = {}
        
        # LRU caches to prevent memory leaks
        self.username_cache = LRUCache(max_size=cache_size)
        self.ownership_history_cache = LRUCache(max_size=cache_size)
        
        # Rate limiter for Toolblox API (120 calls per minute as per API docs)
        self.toolblox_rate_limiter = RateLimiter(calls_per_minute=120)
        
        # Trade counter for proper numbering in exports
        self.trade_counter = 0
        
        self.session = None
        self._cache_clear_task = None
        self._cache_clear_interval = 3600  # Clear caches every hour

    async def initialize_session(self):
        """Initialize the aiohttp session for username lookups with timeout"""
        if self.session is None:
            user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36"
            timeout = aiohttp.ClientTimeout(
                total=60,
                connect=10,
                sock_read=30
            )
            self.session = aiohttp.ClientSession(
                headers={"User-Agent": user_agent},
                timeout=timeout
            )
            
            # Start periodic cache clearing
            self._cache_clear_task = asyncio.create_task(self._periodic_cache_clear())

    async def close_session(self):
        """Close the aiohttp session and cancel cache clearing task"""
        if self._cache_clear_task:
            self._cache_clear_task.cancel()
            try:
                await self._cache_clear_task
            except asyncio.CancelledError:
                pass
            
        if self.session:
            await self.session.close()
            self.session = None

    async def _periodic_cache_clear(self):
        """Periodically clear caches to prevent memory leaks"""
        try:
            while True:
                await asyncio.sleep(self._cache_clear_interval)
                
                console_print("\n[MAINTENANCE] Performing periodic cache maintenance...")
                
                # Keep only recent entries, clear very old data
                old_username_size = len(self.username_cache)
                old_ownership_size = len(self.ownership_history_cache)
                
                self.username_cache.clear()
                self.ownership_history_cache.clear()
                
                console_print(f"[MAINTENANCE] Cleared {old_username_size} usernames, {old_ownership_size} ownership histories")
                
        except asyncio.CancelledError:
            console_print("[MAINTENANCE] Cache maintenance task stopped")

    def is_trade_recent(self, time_occured: int, days_threshold: int = 2) -> bool:
        """Check if trade is within the specified number of days"""
        current_time = int(datetime.now(timezone.utc).timestamp() * 1000)
        threshold_ms = days_threshold * 24 * 60 * 60 * 1000  # Convert days to milliseconds
        return (current_time - time_occured) <= threshold_ms

    async def scan_item_history_unified(self, item_id: str, limit: int) -> None:
        """Unified scan method that uses different approaches based on trade age"""
        try:
            # 1. Clear export files
            console_print("Clearing Output Files...")
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            id_json_path = os.path.join(base_dir, "ID.json")
            name_json_path = os.path.join(base_dir, "Name.json")
            
            with open(id_json_path, "w", encoding="utf-8") as f:
                f.write("")
            with open(name_json_path, "w", encoding="utf-8") as f:
                f.write("")

            await self.fetch_rolimons_data()
            
            item_info = await self.get_limited_item_info(item_id)
            if isinstance(item_info, errors.Request.Failed):
                console_print(f"Failed to get info for {item_id}")
                return

            # Get all owners (0 timestamp means get all)
            all_owners = self.new_owners(item_info, 0)
            
            # Sort by updated time descending (most recent first)
            all_owners.sort(key=lambda x: x[2], reverse=True)
            
            console_print(f"\nAnalyzing {len(all_owners)} copies for item {item_id}...")
            if all_owners:
                console_print(f"Most recent update: {datetime.fromtimestamp(all_owners[0][2]/1000).strftime('%Y-%m-%d %H:%M:%S')}")
            console_print(f"Rate limit: 1 Toolblox API call per second\n")

            trades_found = 0
            total_copies = len(all_owners)
            recent_trades = 0
            old_trades = 0
            
            for idx, (uaid, owner_id, time_occured) in enumerate(all_owners):
                if trades_found >= limit:
                    console_print(f"\n✅ Reached limit of {limit} trades.")
                    break
                
                # Progress indicator
                console_print(f"[{idx + 1}/{total_copies}] Processing UAID: {uaid}...")
                trade_age_days = (int(datetime.now(timezone.utc).timestamp() * 1000) - time_occured) / (24 * 60 * 60 * 1000)
                console_print(f"  > Trade age: {trade_age_days:.1f} days")

                # Choose method based on trade age
                if self.is_trade_recent(time_occured, days_threshold=2):
                    console_print("  > Using LIVE inventory method (Old approach)")
                    recent_trades += 1
                    trade_found = await self._process_trade_live_method(uaid, owner_id, time_occured)
                else:
                    console_print("  > Using HISTORICAL snapshot method (New approach)")
                    old_trades += 1
                    trade_found = await self._process_trade_historical_method(uaid, owner_id, time_occured)
                
                if trade_found:
                    trades_found += 1

            console_print(f"\n📊 Processing Summary:")
            console_print(f"  • Recent trades (≤2 days): {recent_trades}")
            console_print(f"  • Older trades (>2 days): {old_trades}")
            console_print(f"  • Total trades found: {trades_found}")



            if trades_found == 0:
                console_print("\nWarning: No trades found in the analyzed copies.")
            else:
                console_print(f"\nFound {trades_found} trade(s) total!")

        except asyncio.TimeoutError:
            console_print(f"\nError: Timeout scanning item {item_id}")
        except Exception as e:
            console_print(f"\nError scanning item {item_id}: {e}")
            import traceback
            traceback.print_exc()


    async def _process_trade_live_method(self, uaid: int, owner_id: int, time_occured: int) -> bool:
        """Process trade using live inventory method (Old approach)"""
        try:
            # Logic from process_items_batch
            old_owners = await self.get_uaid_past_owners(uaid)
            if not old_owners:
                console_print(f"  > Skipping: No past owners found")
                return False

            try:
                current_index = old_owners.index(str(owner_id))
            except ValueError:
                console_print(f"  > Skipping: Current owner {owner_id} not in history")
                return False

            # Find previous valid owner (first in history that is different from current)
            current_str = str(owner_id)
            old_owner_id = None
            for i in range(current_index + 1, len(old_owners)):
                candidate = old_owners[i]
                if candidate and candidate != current_str:
                    old_owner_id = candidate
                    break
            if old_owner_id is None:
                console_print(f"  > Skipping: No previous valid owner found")
                return False

            console_print(f"  > Candidate: {old_owner_id} -> {owner_id}")

            try:
                possible_received = await self.possible_items_received_live(owner_id, time_occured)
                console_print(f"  > DEBUG: Receiver {owner_id} inventory: {len(possible_received)} items")
            except Exception as e:
                console_print(f"  > Skipping: Failed to fetch receiver inventory: {e}")
                return False

            try:
                possible_sent = await self.possible_items_received_live(old_owner_id, time_occured)
                console_print(f"  > DEBUG: Sender {old_owner_id} inventory: {len(possible_sent)} items")
            except Exception as e:
                console_print(f"  > Skipping: Failed to fetch sender inventory: {e}")
                return False

            if not possible_received:
                console_print(f"  > Skipping: Receiver {owner_id} has empty inventory (no items found)")
                return False
            if not possible_sent:
                console_print(f"  > Skipping: Sender {old_owner_id} has empty inventory (no items found)")
                return False

            items_received = await self.deep_check_items_received(possible_received, owner_id, old_owner_id)
            items_sent = await self.deep_check_items_received(possible_sent, old_owner_id, owner_id)
            
            console_print(f"  > Verification: Received={len(items_received)}, Sent={len(items_sent)}")

            if items_received and items_sent:
                trade_id = str(uuid.uuid4())
                timestamp = int(datetime.now(timezone.utc).timestamp() * 1000)
                trade_time_str = datetime.fromtimestamp(time_occured/1000).strftime('%Y-%m-%d')
                
                # Increment trade counter
                self.trade_counter += 1
                
                # Log to console
                console_print(f"\n{'='*60}")
                console_print(f"[TRADE FOUND - LIVE METHOD #{self.trade_counter}]")
                console_print(f"{'='*60}")
                console_print(f"Trade ID: {trade_id}")
                console_print(f"Date: {trade_time_str}")
                console_print(f"Direction: {old_owner_id} -> {owner_id}")
                console_print(f"Items Sent: {items_received}")
                console_print(f"Items Received: {items_sent}")
                console_print(f"{'='*60}\n")
                
                # Export to JSON files with proper counter
                await self.export_trades(self.trade_counter, trade_time_str, old_owner_id, owner_id, items_received, items_sent)


                return True

        except Exception as e:
            console_print(f"  > Error in live method: {e}")
            return False

    async def _process_trade_historical_method(self, uaid: int, owner_id: int, time_occured: int) -> bool:
        """Process trade using historical snapshot method (New approach)"""
        try:
            # Logic from process_items_batch
            old_owners = await self.get_uaid_past_owners(uaid)
            if not old_owners:
                console_print(f"  > Skipping: No past owners found")
                return False

            try:
                current_index = old_owners.index(str(owner_id))
            except ValueError:
                console_print(f"  > Skipping: Current owner {owner_id} not in history")
                return False

            # Find previous valid owner (first in history that is different from current)
            current_str = str(owner_id)
            old_owner_id = None
            for i in range(current_index + 1, len(old_owners)):
                candidate = old_owners[i]
                if candidate and candidate != current_str:
                    old_owner_id = candidate
                    break
            if old_owner_id is None:
                console_print(f"  > Skipping: No previous valid owner found")
                return False

            console_print(f"  > Candidate: {old_owner_id} -> {owner_id}")

            try:
                receiver_added, receiver_removed = await self.possible_items_received_historical(owner_id, time_occured)
            except Exception as e:
                console_print(f"  > Skipping: Failed to fetch receiver inventory: {e}")
                return False

            try:
                sender_added, sender_removed = await self.possible_items_received_historical(old_owner_id, time_occured)
            except Exception as e:
                console_print(f"  > Skipping: Failed to fetch sender inventory: {e}")
                return False

            # Set intersection: no Toolblox API. Items receiver got = added to receiver AND removed from sender.
            # Items sender got = added to sender AND removed from receiver.
            set_recv_added = set(receiver_added)
            set_recv_removed = set(receiver_removed)
            set_send_added = set(sender_added)
            set_send_removed = set(sender_removed)
            items_received = list(set_recv_added & set_send_removed)
            items_sent = list(set_send_added & set_recv_removed)

            if (not receiver_added and not receiver_removed) or (not sender_added and not sender_removed):
                console_print(f"  > Skipping: One or both users have no inventory snapshot data")
                return False

            console_print(f"  > Verification (set intersection): Received={len(items_received)}, Sent={len(items_sent)}")

            if items_received and items_sent:
                trade_id = str(uuid.uuid4())
                timestamp = int(datetime.now(timezone.utc).timestamp() * 1000)
                trade_time_str = datetime.fromtimestamp(time_occured/1000).strftime('%Y-%m-%d')
                
                # Increment trade counter
                self.trade_counter += 1
                
                # Log to console
                console_print(f"\n{'='*60}")
                console_print(f"[TRADE FOUND - HISTORICAL METHOD #{self.trade_counter}]")
                console_print(f"{'='*60}")
                console_print(f"Trade ID: {trade_id}")
                console_print(f"Date: {trade_time_str}")
                console_print(f"Direction: {old_owner_id} -> {owner_id}")
                console_print(f"Items Sent: {items_received}")
                console_print(f"Items Received: {items_sent}")
                console_print(f"{'='*60}\n")
                
                # Export to JSON files with proper counter
                await self.export_trades(self.trade_counter, trade_time_str, old_owner_id, owner_id, items_received, items_sent)

                
                return True

        except Exception as e:
            console_print(f"  > Error in historical method: {e}")
            return False

    # Live inventory method (Old approach)
    @pass_session
    async def possible_items_received_live(self, user_id: Union[int, str], time_occured: int, session: Optional[aiohttp.ClientSession] = None) -> item_types.ItemsReceived:
        assert session
        user_id = str(user_id)
        html_url = user_types.BASE_PLAYER_DETAILS_URL.replace("{USERID}", user_id)

        max_retries = 10
        retry_delays = [2, 3, 5, 7, 10, 15, 20, 30, 45, 60]  # Exponential backoff up to 1 minute
        
        for attempt in range(max_retries):
            try:
                console_print(f"  > DEBUG: Fetching HTML endpoint for user {user_id} (attempt {attempt + 1}/{max_retries})")
                async with session.get(html_url) as html_response:
                    console_print(f"  > DEBUG: HTML response status: {html_response.status}")
                    
                    # Handle rate limiting with retries
                    if html_response.status == 429:
                        if attempt < max_retries - 1:
                            delay = retry_delays[attempt]
                            console_print(f"  > Rate limited (429) on HTML endpoint, attempt {attempt + 1}/{max_retries}. Waiting {delay}s...")
                            await asyncio.sleep(delay)
                            continue
                        else:
                            raise errors.Request.Failed(f"URL: {html_url}, STATUS: 429 (after {max_retries} attempts)")
                    
                    if html_response.status != 200:
                        raise errors.Request.Failed(f"URL: {html_url}, STATUS: {html_response.status}")
                    extracted_vars = helpers.JSVariableExtractor(await html_response.text()).extract()
                    user_assets_html: user_types.ScannedPlayerAssets = extracted_vars[user_types.BASE_PLAYER_DETAILS_VAR_NAME].value

                possible_items = []

                # Build possible items list solely from HTML data
                # Filter for items acquired within 1 hour of the trade time
                for item_id, item_datas in user_assets_html.items():
                    for item_data in item_datas:
                        # item_data structure: [uaid, serial, -1, timestamp]
                        if abs(time_occured - item_data[3]) <= 3600000:
                            possible_items.append((int(item_id), int(item_data[0])))

                return possible_items

                    
            except asyncio.TimeoutError:
                if attempt < max_retries - 1:
                    delay = retry_delays[attempt]
                    console_print(f"  > DEBUG: Timeout on attempt {attempt + 1}/{max_retries} for user {user_id}. Waiting {delay}s...")
                    await asyncio.sleep(delay)
                    continue
                else:
                    raise errors.Request.Failed(f"Timeout for user {user_id} after {max_retries} attempts")
            except (aiohttp.ClientConnectionError, aiohttp.ServerConnectionError, aiohttp.ServerDisconnectedError) as e:
                if attempt < max_retries - 1:
                    delay = retry_delays[attempt]
                    error_type = type(e).__name__
                    console_print(f"  > DEBUG: {error_type} on attempt {attempt + 1}/{max_retries} for user {user_id}: {str(e)[:100]}")
                    console_print(f"  >        Waiting {delay}s before retry...")
                    await asyncio.sleep(delay)
                    continue
                else:
                    error_type = type(e).__name__
                    raise errors.Request.Failed(f"{error_type} for user {user_id} after {max_retries} attempts: {e}")
            except Exception as e:
                if isinstance(e, errors.Request.Failed):
                    raise
                raise errors.Request.Failed(f"Error fetching inventory for user {user_id}: {e}")
        
        # If we get here, all retries failed
        raise errors.Request.Failed(f"Failed to fetch inventory for user {user_id} after {max_retries} attempts")

    # Historical snapshot method (New approach)
    @pass_session
    async def possible_items_received_historical(self, user_id: Union[int, str], time_occured: int, session: Optional[aiohttp.ClientSession] = None) -> Tuple[item_types.ItemsReceived, item_types.ItemsReceived]:
        assert session
        user_id = str(user_id)
        
        # Get inventory snapshots for day BEFORE and day AFTER trade
        # Convert milliseconds to seconds
        timestamp_ms = time_occured
        timestamp_s = timestamp_ms // 1000
        
        # Day BEFORE trade
        from datetime import datetime, timezone, timedelta
        dt_before = datetime.fromtimestamp(timestamp_s, tz=timezone.utc) - timedelta(days=1)
        start_of_day_before = dt_before.replace(hour=0, minute=0, second=0, microsecond=0)
        timestamp_before = int(start_of_day_before.timestamp())
        
        # Day AFTER trade
        dt_after = datetime.fromtimestamp(timestamp_s, tz=timezone.utc) + timedelta(days=1)
        start_of_day_after = dt_after.replace(hour=0, minute=0, second=0, microsecond=0)
        timestamp_after = int(start_of_day_after.timestamp())
        
        # Fetch both snapshots
        inventory_before = await self._fetch_inventory_snapshot(user_id, timestamp_before, session, "before")
        inventory_after = await self._fetch_inventory_snapshot(user_id, timestamp_after, session, "after")
        
        # Compute differences: added and removed (item_id, uaid) for set-intersection trade detection
        added, removed = self._compute_inventory_differences(inventory_before, inventory_after)
        
        return added, removed
    
    async def _fetch_inventory_snapshot(self, user_id: str, timestamp: int, session: aiohttp.ClientSession, period: str) -> Dict[int, List[int]]:
        """Fetch inventory snapshot for a specific timestamp"""
        history_url = f"https://www.rolimons.com/history/{user_id}?timestamp={timestamp}"
        
        try:
            async with session.get(history_url) as response:
                if response.status != 200:
                    console_print(f"  > Error fetching {period} snapshot for user {user_id}: {response.status}")
                    return {}
                
                extracted_vars = helpers.JSVariableExtractor(await response.text()).extract()
                
                # Extract actual working timestamps from variables
                available_timestamps = []
                if 'asset_snapshot_timestamps' in extracted_vars:
                    available_timestamps = extracted_vars['asset_snapshot_timestamps'].value
                elif 'asset_snapshot_timestamp' in extracted_vars:
                    available_timestamps = [extracted_vars['asset_snapshot_timestamp'].value]
                
                # Find the best timestamp based on period (before/after)
                target_timestamp = timestamp
                best_timestamp = None
                
                if period == "before":
                    # For "before", find the closest timestamp that is <= target
                    best_timestamp = None
                    for ts in available_timestamps:
                        if ts <= target_timestamp:
                            if best_timestamp is None or ts > best_timestamp:
                                best_timestamp = ts
                else:  # period == "after"
                    # For "after", find the closest timestamp that is >= target
                    best_timestamp = None
                    for ts in available_timestamps:
                        if ts >= target_timestamp:
                            if best_timestamp is None or ts < best_timestamp:
                                best_timestamp = ts
                
                # Use the best timestamp found, or fall back to calculated one
                if best_timestamp is not None and best_timestamp != timestamp:
                    console_print(f"  > Debug: Using closest available timestamp: {datetime.fromtimestamp(best_timestamp).strftime('%Y-%m-%d %H:%M:%S')} (target was {datetime.fromtimestamp(timestamp).strftime('%Y-%m-%d %H:%M:%S')})")
                    # Re-fetch with the correct timestamp
                    history_url = f"https://www.rolimons.com/history/{user_id}?timestamp={best_timestamp}"
                    async with session.get(history_url) as timestamp_response:
                        if timestamp_response.status != 200:
                            console_print(f"  > Error fetching {period} snapshot for user {user_id}: {timestamp_response.status}")
                            return {}
                        extracted_vars = helpers.JSVariableExtractor(await timestamp_response.text()).extract()
                else:
                    console_print(f"  > Debug: Using calculated timestamp: {datetime.fromtimestamp(timestamp).strftime('%Y-%m-%d %H:%M:%S')}")
                
                # Try different possible variable names
                possible_var_names = [
                    user_types.BASE_PLAYER_DETAILS_VAR_NAME,
                    'scanned_player_assets',
                    'player_assets',  # This is the correct one for history pages
                    'playerAssets',
                    'assets',
                    'inventory'
                ]
                
                user_assets_html = None
                for var_name in possible_var_names:
                    if var_name in extracted_vars:
                        user_assets_html = extracted_vars[var_name].value
                        break
                
                if user_assets_html is None:
                    console_print(f"  > No assets found in {period} snapshot for user {user_id}")
                    return {}

                # Parse inventory data
                inventory = {}
                
                # Handle different data structures
                if isinstance(user_assets_html, dict):
                    # Check if it's the expected format with item IDs as keys
                    if 'assets' in user_assets_html and isinstance(user_assets_html.get('assets'), dict):
                        # This is the broken format: {'name': '', 'assets': {}, 'timestamp': 0}
                        console_print(f"  > Debug: Empty assets structure found")
                        return {}
                    elif 'assets' in user_assets_html:
                        # Use the nested assets dict
                        user_assets_html = user_assets_html['assets']
                    else:
                        # This is the expected format: {'item_id': [[uaid, None], ...]}
                        pass  # Continue with current user_assets_html
                
                if not hasattr(user_assets_html, 'items'):
                    console_print(f"  > Error: user_assets_html is not iterable, type: {type(user_assets_html)}")
                    return {}
                
                for item_id, item_datas in user_assets_html.items():
                    for item_data in item_datas:
                        # History page format: item_data is [uaid, None]
                        if isinstance(item_data, list) and len(item_data) >= 1:
                            uaid = int(item_data[0])
                            if int(item_id) not in inventory:
                                inventory[int(item_id)] = []
                            inventory[int(item_id)].append(uaid)
                
                console_print(f"  > Debug: {period.capitalize()} snapshot for user {user_id} has {len(inventory)} different item types")
                return inventory
                
        except asyncio.TimeoutError:
            console_print(f"  > Timeout fetching {period} snapshot for user {user_id}")
            return {}
        except Exception as e:
            console_print(f"  > Error fetching {period} snapshot for user {user_id}: {e}")
            return {}
    
    def _compute_inventory_differences(self, inventory_before: Dict[int, List[int]], inventory_after: Dict[int, List[int]]) -> Tuple[item_types.ItemsReceived, item_types.ItemsReceived]:
        """Compute added and removed (item_id, uaid) between before and after inventory snapshots."""
        added_items: item_types.ItemsReceived = []
        removed_items: item_types.ItemsReceived = []
        
        all_item_ids = set(inventory_before.keys()) | set(inventory_after.keys())
        
        for item_id in all_item_ids:
            uaids_before = set(inventory_before.get(item_id, []))
            uaids_after = set(inventory_after.get(item_id, []))
            
            if uaids_before != uaids_after:
                for uaid in uaids_after - uaids_before:
                    added_items.append((item_id, uaid))
                for uaid in uaids_before - uaids_after:
                    removed_items.append((item_id, uaid))
        
        console_print(f"  > Debug: Found {len(added_items)} added, {len(removed_items)} removed between snapshots")
        return added_items, removed_items

    # Copy remaining methods from both versions
    async def fetch_rolimons_data(self):
        console_print("Fetching Rolimons item details...")
        url = "https://api.rolimons.com/items/v2/itemdetails"
        
        for attempt in range(3):
            try:
                timeout = aiohttp.ClientTimeout(total=30, connect=10)
                async with aiohttp.ClientSession(timeout=timeout) as direct_session:
                    async with direct_session.get(url) as response:
                        if response.status == 200:
                            data = await response.json()
                            self.rolimons_items = data.get("items", {})
                            console_print(f"Loaded {len(self.rolimons_items)} items from Rolimons.")
                            return # Success
                        else:
                            console_print(f"  > Attempt {attempt+1}/3 failed: Status {response.status}")
            except asyncio.TimeoutError:
                console_print(f"  > Attempt {attempt+1}/3 timeout")
            except Exception as e:
                console_print(f"  > Attempt {attempt+1}/3 error: {e}")
            
            if attempt < 2:
                console_print("  > Waiting 3 seconds before retry...")
                await asyncio.sleep(3)
                
        console_print("Failed to fetch Rolimons data after 3 attempts.")

    @staticmethod
    @pass_session
    async def get_limited_item_info(item_id: str, session: Optional[aiohttp.ClientSession] = None) -> Union[errors.Request.Failed, item_types.BCCopiesData]:
        assert session
        url = item_types.BASE_GENERIC_ITEM_INFO_URL.replace("{ITEMID}", item_id)
        async with session.get(url) as response:
            if response.status == 200:
                extracted_vars = helpers.JSVariableExtractor(await response.text()).extract()
                return extracted_vars[item_types.BASE_GENERIC_ITEM_INFO_VAR_NAME].value
            raise errors.Request.Failed(f"URL: {url}, STATUS: {response.status}")

    def new_owners(self, bc_copies: item_types.BCCopiesData, check_after_time: int) -> item_types.NewItemOwners:
        items = []
        for i, last_updated in enumerate(bc_copies["bc_updated"]):
            if last_updated > check_after_time:
                items.append((int(bc_copies["bc_uaids"][i]), int(bc_copies["owner_ids"][i]), last_updated))
        return items

    @pass_session
    async def get_uaid_past_owners(self, uaid: Union[int, str], session: Optional[aiohttp.ClientSession] = None) -> List[str]:
        assert session
        
        # Check cache first
        cache_key = f"ownership_{uaid}"
        cached = self.ownership_history_cache.get(cache_key)
        if cached is not None:
            return cached
        
        # Rate limit: Wait before making API call (120 per minute as per API docs)
        await self.toolblox_rate_limiter.acquire()
        
        url = "https://toolblox.app/api/v2/roblox/ownership-history"
        # API key is passed as query parameter, not header
        params = {
            "uaid": str(uaid),
            "api_key": ""
        }
        
        max_retries = 5
        retry_delays = [2, 5, 10, 20, 30]  # Exponential backoff for rate limits/server errors
        
        for attempt in range(max_retries):
            try:
                # Use direct session without proxies for key-based API
                async with session.get(url, params=params, proxy=None) as response:
                    # Handle rate limiting (429)
                    if response.status == 429:
                        if attempt < max_retries - 1:
                            delay = retry_delays[attempt]
                            console_print(f"  > Toolblox rate limited (429). Waiting {delay}s before retry...")
                            await asyncio.sleep(delay)
                            continue
                        else:
                            console_print(f"  > Toolblox rate limited after {max_retries} attempts for UAID {uaid}")
                            return []
                    
                    # Handle server errors (500, 502, 503, 504) with retry
                    if response.status >= 500:
                        if attempt < max_retries - 1:
                            delay = retry_delays[attempt]
                            console_print(f"  > Toolblox server error ({response.status}). Waiting {delay}s before retry...")
                            await asyncio.sleep(delay)
                            continue
                        else:
                            console_print(f"  > Toolblox server error after {max_retries} attempts for UAID {uaid}")
                            return []
                    
                    if response.status != 200:
                        console_print(f"  > Toolblox API Error: {response.status} for UAID {uaid}")
                        return []
                    
                    data = await response.json()
                    history = data.get("ownership_history", [])
                    
                    # 1. Resolve hidden owners sharing the same updated_ts
                    # Map timestamp -> valid_owner_id
                    ts_owner_map = {}
                    for entry in history:
                        uid = entry.get("owner_user_id")
                        ts = entry.get("updated_ts")
                        # If we have a valid int/str ID, store it for this timestamp
                        if uid is not None and ts is not None:
                            ts_owner_map[ts] = uid
                    
                    # 2. Handle "Hidden or Deleted" entries - merge consecutive same-owner entries
                    resolved_history = []
                    i = 0
                    while i < len(history):
                        entry = history[i]
                        uid = entry.get("owner_user_id")
                        ts = entry.get("updated_ts")
                        
                        # If this is a "Hidden or Deleted" entry
                        if uid is None:
                            # Look ahead to see if next entry has same owner as previous
                            if (i > 0 and i < len(history) - 1 and 
                                history[i-1].get("owner_user_id") == history[i+1].get("owner_user_id") and
                                history[i-1].get("updated_ts") == ts and
                                history[i+1].get("updated_ts") == ts):
                                # Skip this "Hidden or Deleted" entry - it's just a temporary state
                                i += 1
                                resolved_history.append(history[i])  # Add the next entry
                                i += 2
                                continue
                        
                        # Normal entry or resolved hidden entry
                        if uid is None and ts in ts_owner_map:
                            entry["owner_user_id"] = ts_owner_map[ts]
                        
                        resolved_history.append(entry)
                        i += 1

                    # 3. Sort by updated_ts descending (Newest -> Oldest)
                    resolved_history.sort(key=lambda x: x.get("updated_ts", 0), reverse=True)
                    
                    # 4. Extract IDs, filtering out any that remain None
                    results = []
                    for entry in resolved_history:
                        uid = entry.get("owner_user_id")
                        if uid is not None:
                            results.append(str(uid))
                    
                    # Cache the result
                    self.ownership_history_cache.set(cache_key, results)
                    
                    return results
                    
            except asyncio.TimeoutError:
                console_print(f"  > Timeout fetching ownership history for UAID {uaid}")
                return []
            except Exception as e:
                console_print(f"  > Error fetching ownership history for UAID {uaid}: {e}")
                return []
        
        # If we get here, all retries failed
        return []

    async def deep_check_items_received(self, predicted_items_received: item_types.ItemsReceived, receiver_id: Union[int, str], sender_id: Union[int, str]) -> item_types.ItemsReceived:
        receiver_id, sender_id = str(receiver_id), str(sender_id)
        received_items = []

        for item_data in predicted_items_received:
            past_owners = await self.get_uaid_past_owners(item_data[1])
            try:
                sender_index = past_owners.index(sender_id)
            except ValueError:
                continue

            try:
                receiver_index = past_owners.index(receiver_id)
            except ValueError:
                receiver_index = None

            if (sender_index == 0 and receiver_index is None) or \
               (receiver_index is not None and receiver_index - sender_index == -1):
                received_items.append(item_data)

        return received_items

    async def export_trades(self, trade_index, timestamp, sender_id, receiver_id, sent_items, received_items):
        sender_name = await self.get_username(str(sender_id))
        receiver_name = await self.get_username(str(receiver_id))
        
        sent_id_str = ", ".join([f"({i}:{u})" for i, u in sent_items])
        recv_id_str = ", ".join([f"({i}:{u})" for i, u in received_items])
        
        id_block = f"[Trade {trade_index}]\n"
        id_block += f"  Timestamp: {timestamp}\n"
        id_block += f"  User {sender_id} -> {receiver_id}\n"
        id_block += f"  Items Sent: {sent_id_str}\n"
        id_block += f"  Items Received: {recv_id_str}\n\n"
        
        def format_item_list_names(items):
            names_parts = []
            total_val = 0
            total_rap = 0
            for iid, uaid in items:
                name, val, rap, proj = self.get_item_details(iid)
                symbol = "⚠️" if proj else ""
                names_parts.append(f"({name}{symbol})")
                total_val += val
                total_rap += rap
            return f"{', '.join(names_parts)} | Value: {total_val:,} Rap: {total_rap:,}"

        sent_name_str = format_item_list_names(sent_items)
        recv_name_str = format_item_list_names(received_items)
        
        name_block = f"[Trade {trade_index}]\n"
        name_block += f"  Timestamp: {timestamp}\n"
        name_block += f"  User {sender_name} -> {receiver_name}\n"
        name_block += f"  Items Sent: {sent_name_str}\n"
        name_block += f"  Items Received: {recv_name_str}\n\n"
        
        # Helper to get absolute path for output files (in project root, parent of 'trademonitor')
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        id_json_path = os.path.join(base_dir, "ID.json")
        name_json_path = os.path.join(base_dir, "Name.json")
        
        with open(id_json_path, "a", encoding="utf-8") as f:
            f.write(id_block)
            
        with open(name_json_path, "a", encoding="utf-8") as f:
            f.write(name_block)

    async def get_username(self, user_id: str) -> str:
        if self.session is None:
            await self.initialize_session()
        
        # Check cache first
        cached = self.username_cache.get(user_id)
        if cached is not None:
            return cached
        
        try:
            url = f"https://users.roblox.com/v1/users/{user_id}"
            async with self.session.get(url) as response:
                if response.status == 200:
                    data = await response.json()
                    name = data.get("name", str(user_id))
                    self.username_cache.set(user_id, name)
                    return name
        except asyncio.TimeoutError:
            pass
        except Exception as e:
            pass
        
        return str(user_id)

    def get_item_details(self, item_id: int):
        """
        Get item details from Rolimons data.
        Returns: (name, value, rap, is_projected)
        """
        sid = str(item_id)
        
        if sid in self.rolimons_items:
            data = self.rolimons_items[sid]
            name = data[0]
            rap = data[2]
            value = data[3]
            if value == -1: 
                value = rap 
            
            is_projected = (data[7] == 1) if len(data) > 7 else False
            
            return (name, value, rap, is_projected)
        else:
            return ("Unknown", 0, 0, False)
