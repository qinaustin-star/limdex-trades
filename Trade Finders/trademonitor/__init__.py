from helpers import pass_session, DBHelper
from trademonitor import helpers
import errors
from trademonitor.data_types import item_types, user_types
from datetime import datetime, timezone, timedelta
from typing import Union, List, Tuple, Optional

import json
import os
import aiohttp
import asyncio
import uuid

class Monitor:
    def __init__(self, db: DBHelper):
        self.check_after_time = int((datetime.now(timezone.utc) - timedelta(hours=10)).timestamp() * 1000)
        self.last_iteration_time: List[int] = []
        self.db = db
        self.rolimons_items = {}
        self.username_cache = {}

    @staticmethod
    @pass_session
    async def get_limited_ids(session: Optional[aiohttp.ClientSession] = None) -> Union[errors.Request.Failed, item_types.ItemDetails]:
        assert session
        async with session.get(item_types.BASE_GENERIC_ITEM_URL) as response:
            if response.status == 200:
                extracted_vars = helpers.JSVariableExtractor(await response.text()).extract()
                return extracted_vars[item_types.BASE_GENERIC_ITEM_VAR_NAME].value
            raise errors.Request.Failed(f"URL: {item_types.BASE_GENERIC_ITEM_URL}, STATUS: {response.status}")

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
                self.last_iteration_time.append(last_updated)
                items.append((int(bc_copies["bc_uaids"][i]), int(bc_copies["owner_ids"][i]), last_updated))
        return items

    @staticmethod
    @pass_session
    async def get_uaid_past_owners(uaid: Union[int, str], session: Optional[aiohttp.ClientSession] = None) -> List[str]:
        assert session
        url = "https://toolblox.app/api/v2/roblox/ownership-history"
        headers = {"x-api-key": ""}
        params = {"uaid": str(uaid)}
        
        async with session.get(url, headers=headers, params=params) as response:
            if response.status != 200:
                print(f"Toolblox API Error: {response.status} for UAID {uaid}")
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
            
            # 2. Backfill hidden entries
            resolved_history = []
            for entry in history:
                uid = entry.get("owner_user_id")
                ts = entry.get("updated_ts")
                
                if uid is None and ts in ts_owner_map:
                    entry["owner_user_id"] = ts_owner_map[ts]
                
                resolved_history.append(entry)

            # 3. Sort by updated_ts descending (Newest -> Oldest)
            resolved_history.sort(key=lambda x: x.get("updated_ts", 0), reverse=True)
            
            # 4. Extract IDs, filtering out any that remain None
            results = []
            for entry in resolved_history:
                uid = entry.get("owner_user_id")
                if uid is not None:
                    results.append(str(uid))
                    
            return results

    async def check_uaid_avaible_for_trade(self, uaid: str) -> bool:
        return await self.db.can_uaid_be_traded(int(uaid))
    
    @pass_session
    async def possible_items_received(self, user_id: Union[int, str], time_occured: int, session: Optional[aiohttp.ClientSession] = None) -> item_types.ItemsReceived:
        assert session
        user_id = str(user_id)
        html_url = user_types.BASE_PLAYER_DETAILS_URL.replace("{USERID}", user_id)
        api_url = user_types.BASE_PLAYER_DETAILS_API_URL.replace("{USERID}", user_id)

        async with session.get(html_url) as html_response:
            if html_response.status != 200:
                raise errors.Request.Failed(f"URL: {html_url}, STATUS: {html_response.status}")
            extracted_vars = helpers.JSVariableExtractor(await html_response.text()).extract()
            user_assets_html: user_types.ScannedPlayerAssets = extracted_vars[user_types.BASE_PLAYER_DETAILS_VAR_NAME].value

        async with session.get(api_url) as api_response:
            if api_response.status != 200:
                raise errors.Request.Failed(f"URL: {api_url}, STATUS: {api_response.status}")
            user_assets_api: user_types.PlayerDetails = await api_response.json()

        possible_items = []

        for item_id, item_uaids in user_assets_api["playerAssets"].items():
            for item_uaid in item_uaids:
                if str(item_uaid) not in [str(item_data[0]) for item_data in user_assets_html.get(item_id, [])]:
                    if await self.check_uaid_avaible_for_trade(str(item_uaid)):
                        possible_items.append((int(item_id), int(item_uaid)))

        for item_id, item_datas in user_assets_html.items():
            for item_data in item_datas:
                if await self.check_uaid_avaible_for_trade(str(item_data[0])):
                    if abs(time_occured - item_data[3]) <= 3600000:
                        possible_items.append((int(item_id), int(item_data[0])))

        return possible_items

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

    async def process_items_batch(self, item_ids: List[str]) -> None:
        for item_id in item_ids:
            try:
                item_info = await self.get_limited_item_info(item_id)
                assert not isinstance(item_info, errors.Request.Failed)

                for uaid, owner_id, time_occured in self.new_owners(item_info, self.check_after_time):
                    old_owners = await self.get_uaid_past_owners(uaid)
                    try:
                        current_index = old_owners.index(str(owner_id))
                    except ValueError:
                        current_index = None

                    old_index = current_index + 1 if current_index is not None else 0
                    if old_index >= len(old_owners):
                        continue

                    old_owner_id = old_owners[old_index]
                    if old_owner_id == str(owner_id):
                        continue

                    possible_received = await self.possible_items_received(owner_id, time_occured)
                    possible_sent = await self.possible_items_received(old_owner_id, time_occured)

                    if not (possible_received and possible_sent):
                        continue

                    items_received = await self.deep_check_items_received(possible_received, owner_id, old_owner_id)
                    items_sent = await self.deep_check_items_received(possible_sent, old_owner_id, owner_id)

                    if items_received and items_sent:
                        trade_id = str(uuid.uuid4())
                        timestamp = int(datetime.now(timezone.utc).timestamp() * 1000)
                        
                        await self.db.insert_trade(trade_id, str(owner_id), str(old_owner_id), timestamp)

                        for item_id, uaid in items_received:
                            await self.db.insert_trade_item(trade_id, str(owner_id), item_id, uaid, True)

                        for item_id, uaid in items_sent:
                            await self.db.insert_trade_item(trade_id, str(old_owner_id), item_id, uaid, False)

            except Exception as e:
                print(f"Error processing item {item_id}: {e}")

        if self.last_iteration_time:
            self.check_after_time = max(self.last_iteration_time)

    async def __call__(self):
        while True:
            try:
                items = await self.get_limited_ids()
                assert not isinstance(items, errors.Request.Failed)
                item_ids = list(items)
                chunk_size = max(1, len(item_ids) // 10)
                tasks = []

                for i in range(0, len(item_ids), chunk_size):
                    chunk = item_ids[i:i + chunk_size]
                    tasks.append(asyncio.create_task(self.process_items_batch(chunk)))

                await asyncio.gather(*tasks)

            except Exception as e:
                print(f"Main loop error: {e}")

            finally:
                if self.last_iteration_time:
                    earliest = min(self.last_iteration_time)
                    if earliest > self.check_after_time:
                        self.check_after_time = earliest
                        self.last_iteration_time = []

    async def fetch_rolimons_data(self):
        print("Fetching Rolimons item details (direct connection)...")
        url = "https://www.rolimons.com/itemapi/itemdetails"
        
        for attempt in range(3):
            try:
                # Use a direct session to bypass potential proxy issues with Rolimons API
                async with aiohttp.ClientSession() as direct_session:
                    async with direct_session.get(url) as response:
                        if response.status == 200:
                            data = await response.json()
                            self.rolimons_items = data.get("items", {})
                            print(f"Loaded {len(self.rolimons_items)} items from Rolimons.")
                            return # Success
                        else:
                            print(f"Attempt {attempt+1}/3 failed: Status {response.status}")
            except Exception as e:
                print(f"Attempt {attempt+1}/3 error: {e}")
            
            if attempt < 2:
                print("Waiting 3 seconds before retry...")
                await asyncio.sleep(3)
                
        print("Failed to fetch Rolimons data after 3 attempts.")

    async def get_username(self, user_id: str) -> str:
        if user_id in self.username_cache:
            return self.username_cache[user_id]
        try:
            url = f"https://users.roblox.com/v1/users/{user_id}"
            async with self.session.get(url) as response:
                if response.status == 200:
                    data = await response.json()
                    name = data.get("name", str(user_id))
                    self.username_cache[user_id] = name
                    return name
        except Exception:
            pass
        return str(user_id)

    def get_item_details(self, item_id: int):
        sid = str(item_id)
        if sid in self.rolimons_items:
            data = self.rolimons_items[sid]
            # Name: 0, RAP: 2, Value: 3, Projected: 7 (1)
            name = data[0]
            rap = data[2]
            value = data[3]
            if value == -1: value = rap 
            is_projected = (data[7] == 1)
            return name, value, rap, is_projected
        return "Unknown", 0, 0, False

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

    async def scan_item_history(self, item_id: str, limit: int) -> None:
        try:
            # 1. Clear export files
            print("Clearing Output Files...")
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            id_json_path = os.path.join(base_dir, "ID.json")
            name_json_path = os.path.join(base_dir, "Name.json")
            
            with open(id_json_path, "w", encoding="utf-8") as f:
                f.write("")
            with open(name_json_path, "w", encoding="utf-8") as f:
                f.write("")

            print("Fetching Rolimons item details...")
            await self.fetch_rolimons_data()
            
            # Check removed as requested
            
            item_info = await self.get_limited_item_info(item_id)
            if isinstance(item_info, errors.Request.Failed):
                print(f"Failed to get info for {item_id}")
                return

            # Get all owners (0 timestamp means get all)
            all_owners = self.new_owners(item_info, 0)
            
            # Sort by updated time descending (most recent first)
            all_owners.sort(key=lambda x: x[2], reverse=True)
            
            print(f"Analyzing {len(all_owners)} copies for item {item_id}...")
            if all_owners:
                print(f"Most recent update: {datetime.fromtimestamp(all_owners[0][2]/1000).strftime('%Y-%m-%d %H:%M:%S')}")

            trades_found = 0
            total_copies = len(all_owners)
            
            for idx, (uaid, owner_id, time_occured) in enumerate(all_owners):
                if trades_found >= limit:
                    print(f"Reached limit of {limit} trades.")
                    break
                
                # Progress indicator
                print(f"Processing copy {idx + 1}/{total_copies} (UAID: {uaid})...")

                # Logic from process_items_batch
                old_owners = await self.get_uaid_past_owners(uaid)
                if not old_owners:
                    print(f"  > Skipping UAID {uaid}: No past owners found (API empty)")
                    continue

                try:
                    current_index = old_owners.index(str(owner_id))
                except ValueError:
                    print(f"  > Skipping UAID {uaid}: Current owner {owner_id} not found in history.")
                    current_index = None

                old_index = current_index + 1 if current_index is not None else 0
                if old_index >= len(old_owners):
                    print(f"  > Skipping UAID {uaid}: No previous owner found (Index {old_index} out of range)")
                    continue

                old_owner_id = old_owners[old_index]
                if old_owner_id == str(owner_id):
                    print(f"  > Skipping UAID {uaid}: Previous owner is same as current ({owner_id})")
                    continue

                print(f"  > Checking Candidate: {old_owner_id} -> {owner_id}")

                try:
                    possible_received = await self.possible_items_received(owner_id, time_occured)
                except Exception as e:
                    print(f"  > Skipping: Failed to fetch inventory for Receiver {owner_id}: {e}")
                    possible_received = None

                try:
                    possible_sent = await self.possible_items_received(old_owner_id, time_occured)
                except Exception as e:
                    print(f"  > Skipping: Failed to fetch inventory for Sender {old_owner_id}: {e}")
                    possible_sent = None

                if not (possible_received and possible_sent):
                    print(f"  > Skipping: Missing inventory data (Recv: {len(possible_received) if possible_received else 0}, Sent: {len(possible_sent) if possible_sent else 0})")
                    continue

                items_received = await self.deep_check_items_received(possible_received, owner_id, old_owner_id)
                items_sent = await self.deep_check_items_received(possible_sent, old_owner_id, owner_id)
                
                print(f"  > Deep Check Results: Received {len(items_received)}, Sent {len(items_sent)}")

                
                if items_received and items_sent:
                    trades_found += 1
                    trade_id = str(uuid.uuid4())
                    timestamp = int(datetime.now(timezone.utc).timestamp() * 1000)
                    
                    trade_time_str = datetime.fromtimestamp(time_occured/1000).strftime('%Y-%m-%d')
                    
                    # Log to console
                    print(f"\n[Trade Found] {trade_id}")
                    print(f"  Timestamp: {trade_time_str}")
                    print(f"  User {old_owner_id} -> {owner_id}")
                    # Flip: Sent first. items_received is what New Owner gained (what Old Owner Sent).
                    print(f"  Items Sent: {items_received}")
                    print(f"  Items Received: {items_sent}")
                    
                    # Export to JSON files
                    await self.export_trades(trades_found, trade_time_str, old_owner_id, owner_id, items_received, items_sent)

                    # Save to DB
                    await self.db.insert_trade(trade_id, str(owner_id), str(old_owner_id), timestamp)
                    for i_id, i_uaid in items_received:
                        await self.db.insert_trade_item(trade_id, str(owner_id), i_id, i_uaid, True)
                    for i_id, i_uaid in items_sent:
                        await self.db.insert_trade_item(trade_id, str(old_owner_id), i_id, i_uaid, False)
                else:
                    pass
                    # print("  > Deep check failed")

            if trades_found == 0:
                print("No recent trades found in the analyzed copies.")

        except Exception as e:
            print(f"Error scanning item {item_id}: {e}")
            import traceback
            traceback.print_exc()
