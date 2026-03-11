import requests
import json
import time
import os
import base64
import pyotp  # pip install pyotp
from collections import defaultdict
import re
import asyncio
import sys

# Add the rolimons wrapper to path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rolimons-wrapper-main'))

# Import rolimons wrapper (required for owner fetching)
try:
    import rolimons  # type: ignore[import]
except ImportError:
    raise ImportError("Rolimons wrapper not available. Please ensure the rolimons-wrapper-main folder exists and aiohttp is installed (pip install aiohttp).")

# WARNING: Using this script may violate Roblox's Terms of Service. Use at your own risk.
# This script automates trading, which is against Roblox ToS. It also uses unofficial APIs and scraping.
# You are responsible for any account actions or bans.

class RobloxTradingBot:
    def __init__(self, roblox_cookie, opt_secret=None, trade_configs=None, only_one_trade_per_tradegroup=False, 
                 start_time_delay=0, owned_min_days=2, owned_max_days=90, last_online_days=14,
                 delay_between_trade_types=1, delay_between_users=5, discord_webhook_url=None,
                 sharking_mode=False, sharking_max_trade_ads=100, sharking_max_user_value=500000,
                 rolimons_roli_data="", rolimons_roli_verification=""):
        # Ensure we're working in the script's directory
        self.script_dir = os.path.dirname(os.path.abspath(__file__))
        os.chdir(self.script_dir)
        
        self.roblox_session = requests.Session()
        self.roblox_cookie = roblox_cookie  # Store original cookie value
        self.roblox_session.cookies['.ROBLOSECURITY'] = roblox_cookie

        self.opt_secret = opt_secret
        self.trade_configs = trade_configs or {}  # Named trade configurations
        self.only_one_trade_per_tradegroup = only_one_trade_per_tradegroup
        
        # Configuration
        self.script_start_time = time.time()
        self.start_time_delay = start_time_delay
        self.owned_min_days = owned_min_days
        self.owned_max_days = owned_max_days
        self.last_online_days = last_online_days
        self.delay_between_trade_types = delay_between_trade_types
        self.delay_between_users = delay_between_users
        self.discord_webhook_url = discord_webhook_url
        self.sharking_mode = sharking_mode
        self.sharking_max_trade_ads = sharking_max_trade_ads
        self.sharking_max_user_value = sharking_max_user_value
        self.rolimons_item_values = None  # Cached item values for sharking mode
        
        # Rolimons session with browser headers and cookies (for sharking mode API calls)
        self.rolimons_session = requests.Session()
        self.rolimons_session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36',
            'Accept': 'application/json, text/javascript, */*; q=0.01',
            'Referer': 'https://www.rolimons.com/',
            'sec-ch-ua': '"Not:A-Brand";v="99", "Google Chrome";v="145", "Chromium";v="145"',
            'sec-ch-ua-mobile': '?0',
            'sec-ch-ua-platform': '"Windows"',
        })
        if rolimons_roli_data:
            self.rolimons_session.cookies.set('_RoliData', rolimons_roli_data, domain='.rolimons.com')
        if rolimons_roli_verification:
            self.rolimons_session.cookies.set('_RoliVerification', rolimons_roli_verification, domain='.rolimons.com')
        
        self.x_csrf_token = self.get_csrf_token()

        # Auto-fetch item names if not provided
        self.item_names_cache = self.load_item_names_cache()
        self.auto_fetch_item_names()
        
        self.user_uaids = {}  # {asset_id: [uaid1, uaid2, ...]}
        self.uaid_on_hold_blacklist = set()
        self.sent_trades_file = 'caches/sent_trades.json'
        self.sent_trades = self.load_sent_trades()
        self.your_user_id = self.get_user_id()
        if self.opt_secret:
            self.validate_opt_secret()
        self.fetch_user_uaids()
        self.filter_blacklisted_uaids()
        self.trade_types = self.generate_trade_types()
        self.cleanup_old_cache_files()
        
        if self.sharking_mode:
            self.fetch_rolimons_item_values()

    def send_discord_webhook(self, content):
        if not self.discord_webhook_url:
            return
        
        data = {
            "content": content,
            "username": ""
        }
        
        try:
            response = requests.post(self.discord_webhook_url, json=data)
            if response.status_code not in [200, 204]:
                print(f"Failed to send Discord webhook: {response.status_code} - {response.text}")
        except Exception as e:
            print(f"Error sending Discord webhook: {e}")

    def fetch_rolimons_item_values(self):
        """Fetch all item values from Rolimons API once at startup."""
        print("Fetching Rolimons item values for sharking mode...")
        try:
            response = self.rolimons_session.get('https://api.rolimons.com/items/v2/itemdetails', timeout=15)
            if response.status_code == 200:
                data = response.json()
                if data.get('success'):
                    self.rolimons_item_values = data.get('items', {})
                    print(f"Successfully loaded {len(self.rolimons_item_values)} item values from Rolimons.")
                else:
                    print("Failed to parse Rolimons item values: success=False")
            else:
                print(f"Failed to fetch Rolimons item values: HTTP {response.status_code}")
        except Exception as e:
            print(f"Error fetching Rolimons item values: {e}")

    def auto_fetch_item_names(self):
        """Automatically fetch item names for asset IDs in trade configurations using Batch API"""
        print("Auto-fetching item names for trade configurations...")
        
        # Collect all unique asset IDs from offering and required items
        all_asset_ids = set()
        
        for config_name, config in self.trade_configs.items():
            # Add offering items
            for asset_id, item_info in config.get('offering_items', {}).items():
                all_asset_ids.add(asset_id)
            
            # Add required items
            for asset_id in config.get('required_items', {}).keys():
                all_asset_ids.add(asset_id)
        
        if not all_asset_ids:
            print("No asset IDs found in trade configurations")
            return
        
        # Check cache first and collect missing IDs
        ids_to_fetch = []
        cached_count = 0
        
        for asset_id in all_asset_ids:
            if str(asset_id) in self.item_names_cache:
                cached_name = self.item_names_cache[str(asset_id)]
                # Update configs immediately for cached items
                for config in self.trade_configs.values():
                    if asset_id in config.get('offering_items', {}):
                        if 'name' not in config['offering_items'][asset_id]:
                            config['offering_items'][asset_id]['name'] = cached_name
                cached_count += 1
            else:
                ids_to_fetch.append(asset_id)
                
        print(f"Found {len(all_asset_ids)} unique asset IDs: {cached_count} cached, {len(ids_to_fetch)} to fetch")
        
        if not ids_to_fetch:
            print("All item names found in cache.")
            return

        # Fetch missing IDs in batches
        batch_size = 100 # Safe limit for catalog API
        url = "https://catalog.roblox.com/v1/catalog/items/details"
        successful_fetches = 0
        failed_fetches = 0
        
        # Ensure we have a CSRF token for POST requests
        if not getattr(self, 'x_csrf_token', None):
            self.x_csrf_token = self.get_csrf_token()

        headers = {
            'x-csrf-token': self.x_csrf_token,
            'Content-Type': 'application/json'
        }

        # Process in batches
        for i in range(0, len(ids_to_fetch), batch_size):
            batch = ids_to_fetch[i : i + batch_size]
            payload = {
                "items": [{"itemType": "Asset", "id": int(aid)} for aid in batch]
            }
            
            # Retry logic for this batch
            max_retries = 3
            batch_success = False
            
            for attempt in range(max_retries):
                try:
                    if i > 0 and attempt == 0:
                        time.sleep(1) # Small delay between batches
                    
                    response = self.roblox_session.post(url, json=payload, headers=headers)
                    
                    if response.status_code == 200:
                        data = response.json()
                        fetched_items = data.get('data', [])
                        
                        # Process fetched items
                        for item_data in fetched_items:
                            r_id = item_data.get('id')
                            # Robox API returns 'name', but sometimes can be 'Name' in other endpoints. 
                            # Catalog API usually returns 'name'.
                            name = item_data.get('name') or item_data.get('Name') or str(r_id)
                            
                            # Cache it
                            self.item_names_cache[str(r_id)] = name
                            successful_fetches += 1
                            
                            # Update configs
                            # Match potentially mismatched types (int vs str)
                            for original_key in batch:
                                if str(original_key) == str(r_id):
                                    for config in self.trade_configs.values():
                                        if original_key in config.get('offering_items', {}):
                                            if 'name' not in config['offering_items'][original_key]:
                                                config['offering_items'][original_key]['name'] = name
                                    break
                        
                        print(f"  ✓ Fetched batch {i//batch_size + 1}/{((len(ids_to_fetch)-1)//batch_size)+1}: {len(fetched_items)} items")
                        batch_success = True
                        break
                    
                    elif response.status_code == 429:
                        print(f"  ⚠ Rate limited on batch {i//batch_size + 1} (attempt {attempt+1}). Waiting 5 seconds...")
                        time.sleep(5)
                        continue
                    
                    elif response.status_code == 403 and response.headers.get('x-csrf-token'):
                        print("  ⚠ CSRF validation failed, refreshing token...")
                        self.x_csrf_token = response.headers.get('x-csrf-token')
                        headers['x-csrf-token'] = self.x_csrf_token
                        continue
                        
                    else:
                        print(f"  ✗ Batch fetch failed (attempt {attempt+1}): Status {response.status_code}")
                        if attempt < max_retries - 1:
                            time.sleep(1)
                            continue
                        else:
                            if response.text:
                                print(f"    Response: {response.text[:200]}")
                            
                except Exception as e:
                    print(f"  ✗ Error fetching batch (attempt {attempt+1}): {e}")
                    if attempt < max_retries - 1:
                        time.sleep(1)
            
            if not batch_success:
                failed_fetches += len(batch)

        print(f"Auto-fetching complete. Success: {successful_fetches}, Failed: {failed_fetches}")
        self.save_item_names_cache()

    def load_item_names_cache(self):
        """Load cached item names to avoid repeated API calls"""
        cache_file = 'caches/item caches/item_names_cache.json'
        try:
            if os.path.exists(cache_file):
                with open(cache_file, 'r') as f:
                    return json.load(f)
        except (json.JSONDecodeError, Exception) as e:
            print(f"Warning: Could not load item names cache: {e}")
        return {}
    
    def save_item_names_cache(self):
        """Save item names cache to disk"""
        cache_file = 'caches/item caches/item_names_cache.json'
        try:
            with open(cache_file, 'w') as f:
                json.dump(self.item_names_cache, f, indent=2)
        except Exception as e:
            print(f"Warning: Could not save item names cache: {e}")

    def validate_opt_secret(self):
        if not re.match(r'^[A-Z2-7]+=*$', self.opt_secret):
            print("OPT_SECRET invalid: Not a valid base32 string.")
            return
        try:
            totp = pyotp.TOTP(self.opt_secret).now()
            print(f"OPT_SECRET valid: Generated 6-digit TOTP code ({totp}).")
        except Exception as e:
            print(f"OPT_SECRET invalid: Failed to generate TOTP code: {e}")

    def get_csrf_token(self):
        try:
            response = self.roblox_session.post('https://auth.roblox.com/v2/logout')
            if response.status_code == 403:
                return response.headers.get('x-csrf-token')
            elif response.status_code == 401:
                print("Invalid Roblox cookie (.ROBLOSECURITY) or session expired.")
        except Exception as e:
            print(f"Error fetching CSRF token: {e}")
        return None

    def get_user_id(self):
        try:
            response = self.roblox_session.get('https://users.roblox.com/v1/users/authenticated')
            if response.status_code == 200:
                return response.json().get('id')
            elif response.status_code in [401, 403]:
                print("Invalid Roblox cookie (.ROBLOSECURITY) or session expired.")
            else:
                print(f"Failed to authenticate user (status {response.status_code})")
        except Exception as e:
            print(f"Error fetching user ID: {e}")
        return None

    def fetch_user_uaids(self):
        if not self.trade_configs:
            print("Please provide your trade configurations.")
            return
        
        # Collect all offering items from all trade configs
        all_offering_items = {}
        for config_name, config in self.trade_configs.items():
            for asset_id, info in config['offering_items'].items():
                if asset_id not in all_offering_items:
                    # Make a copy of the info dict to avoid modifying the original config
                    all_offering_items[asset_id] = info.copy()
                else:
                    # If same item appears in multiple configs, use the higher quantity
                    all_offering_items[asset_id]['qty'] = max(
                        all_offering_items[asset_id]['qty'], 
                        info['qty']
                    )
        
        try:
            cursor = None
            while True:
                url = f'https://inventory.roblox.com/v1/users/{self.your_user_id}/assets/collectibles?sortOrder=Asc&limit=100'
                if cursor:
                    url += f'&cursor={cursor}'
                response = self.roblox_session.get(url)
                if response.status_code == 200:
                    data = response.json()
                    for item in data.get('data', []):
                        asset_id = item['assetId']
                        # Get ALL UAIDs for offering items, not just up to required quantity
                        if asset_id in all_offering_items:
                            uaid = item['userAssetId']
                            self.user_uaids.setdefault(asset_id, []).append(uaid)
                    cursor = data.get('nextPageCursor')
                    if not cursor:
                        break
                else:
                    print(f"Error fetching inventory: {response.status_code}")
                    break
            for asset_id, info in all_offering_items.items():
                qty = info.get('qty', 0)
                name = info.get('name', str(asset_id))
                total_uaids = len(self.user_uaids.get(asset_id, []))
                if total_uaids < qty:
                    print(f"Not enough UAIDs found for {name} (need {qty}, found {total_uaids})")
                else:
                    print(f"Found {total_uaids} UAIDs for {name} (need {qty})")
        except Exception as e:
            print(f"Error fetching UAIDs: {e}")

    def generate_trade_types(self):
        """Generate trade types based on trade configurations - one trade per config"""
        trade_types = []
        
        for config_name, config in self.trade_configs.items():
            required_items = config['required_items']
            
            # Create one trade type per configuration (all required items together)
            # Create description with all offering items
            offering_items_desc = []
            for asset_id, item_info in config["offering_items"].items():
                qty = item_info.get('qty', 1)
                name = item_info.get('name', str(asset_id))
                if qty > 1:
                    offering_items_desc.append(f"{qty}x {name}")
                else:
                    offering_items_desc.append(name)
            offer_robux = config.get('offering_robux', 0)
            if offer_robux:
                offering_items_desc.append(f"Robux {offer_robux}")
            offering_desc = " + ".join(offering_items_desc)
            required_items_desc = []
            for item_id, qty in required_items.items():
                item_name = str(item_id)
                if str(item_id) in self.item_names_cache:
                    item_name = self.item_names_cache[str(item_id)]
                else:
                    for config in self.trade_configs.values():
                        if 'offering_items' in config:
                            for asset_id, item_info in config['offering_items'].items():
                                if asset_id == item_id and 'name' in item_info:
                                    item_name = item_info['name']
                                    break
                            if item_name != str(item_id):
                                break
                if qty > 1:
                    required_items_desc.append(f"{qty}x {item_name}")
                else:
                    required_items_desc.append(item_name)
            req_robux = config.get('required_robux', 0)
            if req_robux:
                required_items_desc.append(f"Robux {req_robux}")
            required_desc = ", ".join(required_items_desc)
            trade_types.append({
                'type': config_name,
                'config_name': config_name,
                'required_items': required_items,
                'description': f'{config_name}: {offering_desc} for {required_desc}'
            })
        
        print(f"Generated {len(trade_types)} trade types:")
        for trade_type in trade_types:
            print(f"  - {trade_type['type']}: {trade_type['description']}")
        
        return trade_types

    def load_sent_trades(self):
        try:
            if os.path.exists(self.sent_trades_file):
                with open(self.sent_trades_file, 'r') as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data
                    else:
                        print(f"Warning: {self.sent_trades_file} contains unexpected data format. Expected dict, got {type(data)}")
                        return {}
            else:
                print(f"{self.sent_trades_file} not found. Starting with empty trade history.")
        except json.JSONDecodeError as e:
            print(f"Error parsing sent_trades.json (invalid JSON): {e}")
        except Exception as e:
            print(f"Error loading sent_trades.json: {e}")
        return {}

    def save_sent_trades(self):
        max_retries = 3
        for attempt in range(max_retries):
            try:
                # Create directory if it doesn't exist
                os.makedirs(os.path.dirname(os.path.abspath(self.sent_trades_file)), exist_ok=True)
                
                # Write the file directly with retry logic
                with open(self.sent_trades_file, 'w') as f:
                    json.dump(self.sent_trades, f)
                total_trades = sum(len(trade_types) for trade_types in self.sent_trades.values())
                print(f"Successfully saved {total_trades} trades across {len(self.sent_trades)} users to {self.sent_trades_file}")
                return  # Success, exit the retry loop
                
            except PermissionError as e:
                if attempt < max_retries - 1:
                    print(f"[WARNING] Permission denied (attempt {attempt + 1}/{max_retries}), retrying...")
                    time.sleep(0.5)  # Wait a bit before retrying
                    continue
                else:
                    print(f"[ERROR] Permission denied saving sent_trades.json after {max_retries} attempts: {e}")
                    print(f"Current directory: {os.getcwd()}")
                    print(f"Directory writable: {os.access('.', os.W_OK)}")
                    return
            except Exception as e:
                if attempt < max_retries - 1:
                    print(f"[WARNING] Error saving file (attempt {attempt + 1}/{max_retries}): {e}")
                    time.sleep(0.5)
                    continue
                else:
                    print(f"Error saving sent_trades.json after {max_retries} attempts: {e}")
                    import traceback
                    print(f"Full error details: {traceback.format_exc()}")
                    return

    def parse_owned_duration(self, text):
        text = text.lower().strip()
        try:
            if 'ago' in text:
                parts = text.split()
                num = float(parts[0])
                unit = parts[1].replace('ago', '').rstrip('s')
                if unit == 'minute':
                    return num / (60 * 24)  # Convert to days
                elif unit == 'hour':
                    return num / 24.0
                elif unit == 'day':
                    return num
                elif unit == 'week':
                    return num * 7
                elif unit == 'month':
                    return num * 30
                elif unit == 'year':
                    return num * 365
        except:
            pass
        return 0

    def load_blacklisted_uaids(self):
        """Load blacklisted UAIDs from cache file"""
        cache_file = 'caches/blacklisted_uaids.json'
        try:
            if os.path.exists(cache_file):
                with open(cache_file, 'r') as f:
                    data = json.load(f)
                    # Convert all UAIDs to strings for consistent comparison
                    blacklisted = set(str(uaid) for uaid in data.get('blacklisted_uaids', []))
                    print(f"Loaded {len(blacklisted)} blacklisted UAIDs from cache file")
                    return blacklisted
            else:
                # Create empty cache file if it doesn't exist
                os.makedirs(os.path.dirname(cache_file), exist_ok=True)
                with open(cache_file, 'w') as f:
                    json.dump({'blacklisted_uaids': []}, f, indent=2)
                print("Created empty blacklisted UAIDs cache file")
                return set()
        except (json.JSONDecodeError, Exception) as e:
            print(f"Warning: Could not load blacklisted UAIDs cache: {e}")
            return set()

    def filter_blacklisted_uaids(self):
        """Filter out blacklisted UAIDs from user_uaids after fetching all UAIDs"""
        print("\nFiltering blacklisted UAIDs...")
        blacklisted_uaids = self.load_blacklisted_uaids()
        
        if not blacklisted_uaids:
            print("No blacklisted UAIDs found in cache file")
            return
        
        removed_count = 0
        for asset_id, uaids in self.user_uaids.items():
            original_count = len(uaids)
            # Filter out blacklisted UAIDs (convert to string for comparison)
            filtered_uaids = [uaid for uaid in uaids if str(uaid) not in blacklisted_uaids]
            removed = original_count - len(filtered_uaids)
            if removed > 0:
                removed_count += removed
                # Get item name from trade configs or cache
                name = str(asset_id)
                for config in self.trade_configs.values():
                    if asset_id in config.get('offering_items', {}):
                        name = config['offering_items'][asset_id].get('name', str(asset_id))
                        break
                if name == str(asset_id) and str(asset_id) in self.item_names_cache:
                    name = self.item_names_cache[str(asset_id)]
                print(f"  Removed {removed} blacklisted UAID(s) for {name} (asset {asset_id})")
            self.user_uaids[asset_id] = filtered_uaids
        
        if removed_count > 0:
            print(f"Filtered out {removed_count} blacklisted UAID(s) total")
        else:
            print("No blacklisted UAIDs found in your offering items")

    def get_item_owners(self, item_id, min_days=None, max_days=None, max_users=None, required_qty=1):
        """
        Fetch item owners using Rolimons API.
        
        Uses bc_copies_data which contains only Premium members (who can trade).
        Always does a full fetch and caches all owners.
        Filters by:
        - min_days <= ownership duration < max_days (configurable)
        - last_online <= last_online_days (configurable)
        - max_users limit (applied after cache, for single-item trades)
        - required_qty (minimum copies owned)
        """
        # Set defaults from instance config if not provided
        if min_days is None: min_days = self.owned_min_days
        if max_days is None: max_days = self.owned_max_days

        # Check cache first
        cache_file = f"caches/item caches/owners_cache_{item_id}.json"
        if os.path.exists(cache_file):
            try:
                with open(cache_file, 'r') as f:
                    cache_data = json.load(f)
                    cache_time = cache_data.get('timestamp', 0)
                    current_time = time.time()
                    if current_time - cache_time < 3600:
                        all_owners = cache_data.get('owners', [])
                        print(f"Using cached data for item {item_id} (age: {(current_time - cache_time)/60:.1f} minutes)")
                        # If max_users is set, filter the cached results
                        if max_users is not None:
                            user_items = defaultdict(list)
                            eligible_users = set()
                            filtered_owners = []
                            for o in all_owners:
                                filtered_owners.append(o)
                                user_items[o['user_id']].append(o['uaid'])
                                if len(user_items[o['user_id']]) >= required_qty:
                                    eligible_users.add(o['user_id'])
                                    if len(eligible_users) >= max_users:
                                        break
                            return filtered_owners
                        return all_owners
                    else:
                        print(f"Cache expired for item {item_id}, fetching fresh data...")
            except (json.JSONDecodeError, KeyError):
                print(f"Cache file corrupted for item {item_id}, fetching fresh data...")
        
        # Always do a full fetch (no max_users limit) so we cache all owners
        try:
            owners = self._get_item_owners_api(item_id, min_days, max_days, required_qty)
            fetch_completed_successfully = True
        except Exception as e:
            print(f"API fetch failed for item {item_id}: {e}")
            import traceback
            traceback.print_exc()
            owners = []
            fetch_completed_successfully = False
        
        # Save full results to cache
        if fetch_completed_successfully:
            try:
                cache_data = {
                    'timestamp': time.time(),
                    'owners': owners
                }
                os.makedirs(os.path.dirname(cache_file), exist_ok=True)
                with open(cache_file, 'w') as f:
                    json.dump(cache_data, f, indent=2)
                print(f"Cached {len(owners)} owners for item {item_id}")
            except Exception as e:
                print(f"Failed to cache data for item {item_id}: {e}")
                import traceback
                traceback.print_exc()
        else:
            print(f"Fetch interrupted for item {item_id}. Not saving partial cache ({len(owners)} owners collected).")
        
        # If max_users is set, filter results before returning
        if max_users is not None:
            user_items = defaultdict(list)
            eligible_users = set()
            filtered_owners = []
            for o in owners:
                filtered_owners.append(o)
                user_items[o['user_id']].append(o['uaid'])
                if len(user_items[o['user_id']]) >= required_qty:
                    eligible_users.add(o['user_id'])
                    if len(eligible_users) >= max_users:
                        break
            owners = filtered_owners
        
        print(f"Fetched {len(owners)} owners for item {item_id}.")
        return owners

    def _get_item_owners_api(self, item_id, min_days=None, max_days=None, required_qty=1):
        """
        Fetch all item owners using Rolimons API wrapper.
        Uses bc_copies_data which contains only Premium members (who can trade).
        Always fetches all owners (no max_users limit) so the full result can be cached.
        """
        # Set defaults from instance config if not provided
        if min_days is None: min_days = self.owned_min_days
        if max_days is None: max_days = self.owned_max_days
        
        print(f"Fetching owners for item {item_id} via Rolimons API...")
        
        # Run the async function synchronously with retry on Rolimons rate limits (HTTP 429)
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            last_error = None
            for attempt in range(20):
                try:
                    item_data = loop.run_until_complete(rolimons.item_info(str(item_id)))
                    break
                except Exception as e:
                    last_error = e
                    msg = str(e)
                    is_rate_limited = "STATUS: 429" in msg
                    if is_rate_limited and attempt < 19:
                        print(f"Rolimons rate limited for item {item_id} (attempt {attempt + 1}/20). Waiting 0.5 seconds before retry...")
                        time.sleep(0.5)
                        continue
                    # Not a 429 or out of retries – re-raise
                    raise
            else:
                # Safety: if loop exits without break and without raising (shouldn't happen), raise last error
                if last_error:
                    raise last_error
                raise RuntimeError(f"Failed to fetch Rolimons data for item {item_id} after retries.")
        finally:
            loop.close()
        
        if not item_data or not item_data.bc_copies_data:
            print(f"No BC copies data available for item {item_id}")
            return []
        
        current_time = time.time()
        owners = []
        
        for bc_copy in item_data.bc_copies_data:
            # Skip if owner_id is None (shouldn't happen for BC copies, but safety check)
            if bc_copy.owner_id is None:
                continue
            
            # Calculate days owned from bc_updated timestamp
            # bc_updated is in MILLISECONDS, so divide by 1000 to get seconds
            bc_updated_seconds = bc_copy.bc_updated / 1000 if bc_copy.bc_updated > 1e12 else bc_copy.bc_updated
            days_owned = (current_time - bc_updated_seconds) / 86400  # seconds to days
            
            # Calculate last online days from bc_last_online timestamp
            # bc_last_online is already in SECONDS
            if bc_copy.bc_last_online:
                last_online_days = (current_time - bc_copy.bc_last_online) / 86400
            else:
                last_online_days = 999  # Treat unknown as very old
            
            # Apply filters: last_online <= configured days
            if last_online_days > self.last_online_days:
                continue
            
            # Apply filters: min_days <= days_owned < max_days
            if not (min_days <= days_owned < max_days):
                continue
            
            # Create owner entry matching the expected format
            owners.append({
                'user_id': bc_copy.owner_id,
                'username': bc_copy.owner_name,
                'owned_since': f"{days_owned:.1f} days ago",
                'serial': bc_copy.bc_serial if bc_copy.bc_serial else "N/A",
                'uaid': str(bc_copy.bc_uaid),
                'last_online': f"{last_online_days:.1f} days ago"
            })
        
        print(f"API returned {len(owners)} valid owners for item {item_id}")
        return owners


    def parse_trade_group(self, trade_type_name):
        m = re.match(r'^([A-Za-z]+)(\d+)?', str(trade_type_name))
        group = m.group(1) if m else str(trade_type_name)
        importance = int(m.group(2)) if m and m.group(2) else 1000000000
        return group, importance

    def find_candidates_for_trade_type(self, trade_type):
        """Find candidates for a specific trade type"""
        required_items = trade_type['required_items']
        candidates_set = None
        all_filtered_users = {}
        single_item = len(required_items) == 1 and list(required_items.values())[0] == 1
        for asset_id, qty in required_items.items():
            owners = self.get_item_owners(asset_id, required_qty=qty, max_users=100) if single_item else self.get_item_owners(asset_id, required_qty=qty)
            user_groups = defaultdict(list)
            for o in owners:
                user_groups[o['user_id']].append({
                    'days': self.parse_owned_duration(o['owned_since']),
                    'username': o['username'],
                    'uaid': o['uaid'],
                    'owned_since': o['owned_since']
                })
            filtered_users = {}
            for u, g in user_groups.items():
                if len(g) >= qty and all(item['days'] >= self.owned_min_days and item['days'] < self.owned_max_days for item in g):
                    # Sort by owned duration (oldest first) and take the required quantity
                    sorted_items = sorted(g, key=lambda x: x['days'], reverse=True)
                    filtered_users[u] = {
                        'username': g[0]['username'], 
                        'uaids': [item['uaid'] for item in sorted_items[:qty]],
                        'owned_since': sorted_items[0]['owned_since'],
                        'days_owned': sorted_items[0]['days']
                    }
            
            # Store users from this item
            all_filtered_users[asset_id] = filtered_users
            
            user_set = set(filtered_users.keys())
            if candidates_set is None:
                candidates_set = user_set
            else:
                candidates_set &= user_set
            print(f"Filtered {len(user_set)} users for item {asset_id} in trade type {trade_type['type']}")
        
        # Build final candidates by combining UAIDs from all items for users who have all items
        final_candidates = {}
        for user_id in candidates_set:
            username = None
            all_uaids = []
            max_days_owned = 0
            owned_since = None
            
            # Collect username and UAIDs from all items
            for asset_id in required_items.keys():
                if user_id in all_filtered_users[asset_id]:
                    user_data = all_filtered_users[asset_id][user_id]
                    if username is None:  # Use username from first item
                        username = user_data['username']
                    all_uaids.extend(user_data['uaids'])
                    # Track the maximum days owned (most recent acquisition)
                    if user_data['days_owned'] > max_days_owned:
                        max_days_owned = user_data['days_owned']
                        owned_since = user_data['owned_since']
            
            if username:  # Only add if we found the user in all items
                final_candidates[user_id] = {
                    'username': username,
                    'uaids': all_uaids,
                    'days_owned': max_days_owned,
                    'owned_since': owned_since
                }
        
        print(f"Found {len(final_candidates)} users for trade type {trade_type['type']}")
        return final_candidates

    def find_candidates(self):
        """Find candidates for all trade types and organize by trade type"""
        all_candidates = {}
        
        for trade_type in self.trade_types:
            print(f"\nFinding candidates for trade type: {trade_type['type']}")
            candidates = self.find_candidates_for_trade_type(trade_type)
            
            all_candidates[trade_type['type']] = {
                'trade_type': trade_type,
                'candidates': candidates
            }
            
            print(f"Found {len(candidates)} candidates for {trade_type['type']}")
        
        return all_candidates

    def get_global_user_priority(self, all_candidates):
        """Create a global priority list of users sorted by their oldest owned item (youngest oldest item first)"""
        user_priorities = {}  # {user_id: {'username': str, 'oldest_days': float, 'trade_types': [str], 'all_trade_types': [str]}}
        
        # Collect all users from all trade types
        for trade_type_name, trade_data in all_candidates.items():
            for user_id, info in trade_data['candidates'].items():
                if user_id not in user_priorities:
                    user_priorities[user_id] = {
                        'username': info['username'],
                        'oldest_days': info['days_owned'],
                        # trade_types: will be filtered based on ONLY_ONE_TRADE_PER_TRADEGROUP / sent history
                        'trade_types': [],
                        # all_trade_types: every trade this user qualifies for (for logging)
                        'all_trade_types': []
                    }
                
                # Track the oldest days owned across all trade types
                if info['days_owned'] > user_priorities[user_id]['oldest_days']:
                    user_priorities[user_id]['oldest_days'] = info['days_owned']
                
                # Add this trade type to the user's collections
                user_priorities[user_id]['trade_types'].append(trade_type_name)
                user_priorities[user_id]['all_trade_types'].append(trade_type_name)
        
        # Filter out users we've already sent all their available trade types to
        filtered_user_priorities = {}
        for user_id, user_data in user_priorities.items():
            user_id_str = str(user_id)
            # Start from all_trade_types so logging is independent from ONLY_ONE_TRADE_PER_TRADEGROUP
            available_trade_types = []
            
            # Check which trade types we haven't sent to this user yet
            for trade_type_name in user_data['all_trade_types']:
                sent = self.sent_trades.get(user_id_str, [])
                if '*' in sent or trade_type_name in sent:
                    continue
                available_trade_types.append(trade_type_name)
            
            if self.only_one_trade_per_tradegroup:
                # Check which trade groups have already been sent to this user
                sent = self.sent_trades.get(user_id_str, [])
                sent_groups = set()
                for sent_trade_type in sent:
                    if sent_trade_type != '*':  # Skip wildcard entries
                        group, _ = self.parse_trade_group(sent_trade_type)
                        sent_groups.add(group)
                
                # Filter out types where the group has already been sent
                filtered_types = []
                for t in available_trade_types:
                    group, importance = self.parse_trade_group(t)
                    # Skip if a trade in this group has already been sent
                    if group in sent_groups:
                        continue
                    filtered_types.append(t)
                
                # Within each group, keep only the best (lowest importance number) so we only ATTEMPT one trade per group
                filtered_types.sort(key=lambda t: self.parse_trade_group(t)[1])
                deduped_types = []
                seen_groups = set()
                for t in filtered_types:
                    group, _ = self.parse_trade_group(t)
                    if group in seen_groups:
                        continue
                    seen_groups.add(group)
                    deduped_types.append(t)
                available_trade_types = deduped_types
            
            if available_trade_types:
                filtered_user_priorities[user_id] = {
                    'username': user_data['username'],
                    'oldest_days': user_data['oldest_days'],
                    # trade_types: what we will actually attempt to send
                    'trade_types': available_trade_types,
                    # all_trade_types: every trade they qualify for (for logging to users.txt)
                    'all_trade_types': user_data['all_trade_types']
                }
        
        # Sort users by oldest days owned (ascending - youngest oldest item first)
        sorted_users = sorted(filtered_user_priorities.items(), 
                            key=lambda x: x[1]['oldest_days'], 
                            reverse=False)
        
        print(f"\nGlobal user priority list (sorted by oldest owned item - youngest oldest first):")
        for i, (user_id, data) in enumerate(sorted_users[:10], 1):  # Show top 10
            all_types_preview = data.get('all_trade_types', data['trade_types'])
            print(f"  {i}. {data['username']} - {data['oldest_days']:.1f} days - Trade types: {', '.join(all_types_preview)}")
        
        # Save top 100 to users.txt
        self._write_users_txt(sorted_users, header="Global user priority list (sorted by oldest owned item - youngest oldest first)")
        
        return sorted_users

    def _write_users_txt(self, sorted_users, header="User priority list"):
        """Write top 100 users to users.txt"""
        try:
            with open('users.txt', 'w', encoding='utf-8') as f:
                f.write(f"{header}:\n")
                for i, (user_id, data) in enumerate(sorted_users[:100], 1):
                    all_types = data.get('all_trade_types', data['trade_types'])
                    f.write(f"  {i}. {data['username']} - {data['oldest_days']:.1f} days - Trade types: {', '.join(all_types)}\n")
            print(f"Top {min(100, len(sorted_users))} users saved to users.txt")
        except Exception as e:
            print(f"Error saving users.txt: {e}")

    def fetch_player_inventory_value(self, user_id, use_rolimons_values=False):
        """Fetch a player's total inventory value using the Roblox collectibles API.
        Sums recentAveragePrice (RAP) or Rolimons values across all collectible pages.
        Returns total value as int, or None on failure."""
        total_value = 0
        cursor = ""
        
        while True:
            url = f"https://inventory.roblox.com/v1/users/{user_id}/assets/collectibles?limit=100&sortOrder=Asc"
            if cursor:
                url += f"&cursor={cursor}"
            
            success_for_page = False
            for attempt in range(20):
                try:
                    response = requests.get(url, headers={'accept': 'application/json'}, timeout=15)
                    if response.status_code == 200:
                        data = response.json()
                        for item in data.get('data', []):
                            rap = item.get('recentAveragePrice', 0) or 0
                            
                            if use_rolimons_values and self.rolimons_item_values:
                                asset_id = str(item.get('assetId'))
                                item_info = self.rolimons_item_values.get(asset_id)
                                if item_info and len(item_info) > 4:
                                    roli_val = item_info[4]
                                    if roli_val > 0:
                                        total_value += roli_val
                                    else:
                                        total_value += rap
                                else:
                                    total_value += rap
                            else:
                                total_value += rap
                        
                        next_cursor = data.get('nextPageCursor')
                        if next_cursor:
                            cursor = next_cursor
                        else:
                            cursor = None
                        success_for_page = True
                        break  # Break retry loop, successfully fetched this page
                    elif response.status_code == 429:
                        if attempt < 19:
                            print(f"  Rate limited fetching inventory for {user_id} (attempt {attempt+1}/20). Waiting 5s...")
                            time.sleep(5)
                            continue
                        else:
                            print(f"  Failed to fetch inventory for {user_id} after 20 retries (HTTP 429).")
                            return None
                    elif response.status_code == 403:
                        return None  # Privacy enabled
                    else:
                        print(f"  Failed to fetch inventory for {user_id}: HTTP {response.status_code}")
                        return None
                except Exception as e:
                    if attempt < 19:
                        print(f"  Error fetching inventory for {user_id} (attempt {attempt+1}/20): {e}. Waiting 5s...")
                        time.sleep(5)
                        continue
                    else:
                        print(f"  Error fetching inventory for {user_id} after 20 retries: {e}")
                        return None
            
            # If we exhausted retries and didn't succeed
            if not success_for_page:
                return None
                
            # If there's no next cursor, we're done paginating
            if not cursor:
                break
                
        return total_value

    def fetch_player_trade_ad_count(self, user_id):
        """Fetch a player's trade ad count by scraping the Rolimons playertrades page.
        Counts elements in the trade_ads JS array using regex.
        Returns count as int, or None on failure.
        Rate limited by caller (5s between calls)."""
        url = f"https://www.rolimons.com/playertrades/{user_id}"
        
        for attempt in range(5):
            try:
                response = self.rolimons_session.get(url, timeout=15)
                if response.status_code == 200:
                    html = response.text
                    
                    # The trade ads are stored in a JS array: var trade_ads = [[ad_id, timestamp, user_id, "username", ...
                    # We can simply count the occurrences of `[<numbers>, <numbers>, {user_id},`
                    pattern = r'\[\d+,\s*\d+,\s*' + str(user_id) + r','
                    matches = re.findall(pattern, html)
                    count = len(matches)
                    
                    return count
                elif response.status_code == 429:
                    if attempt < 4:
                        print(f"  Rate limited on trade ads for {user_id} (attempt {attempt+1}/5). Waiting 10s...")
                        time.sleep(10)
                        continue
                    else:
                        print(f"  Rate limited on trade ads for {user_id} after 5 retries. Skipping.")
                        return None
                elif response.status_code == 403:
                    print(f"  Forbidden fetching trade ads for {user_id}")
                    return None
                else:
                    print(f"  Unexpected status {response.status_code} for trade ads of {user_id}")
                    return None
            except Exception as e:
                if attempt < 4:
                    print(f"  Error fetching trade ads for {user_id} (attempt {attempt+1}/5): {e}")
                    time.sleep(5)
                    continue
                else:
                    print(f"  Failed to fetch trade ads for {user_id} after 5 retries: {e}")
                    return None
        return None

    def apply_sharking_filter(self, global_user_priority, all_candidates):
        """Filter candidates based on sharking mode criteria.
        Keeps users who:
        - Have fewer trade ads than sharking_max_trade_ads
        - Have total inventory RAP value <= sharking_max_user_value
        Returns filtered list of (user_id, user_data) tuples."""
        
        print(f"\n{'='*60}")
        print(f"SHARKING MODE ACTIVE")
        print(f"  Max trade ads: {self.sharking_max_trade_ads}")
        print(f"  Max user value: {self.sharking_max_user_value:,}")
        print(f"  Total candidates to check: {len(global_user_priority)}")
        print(f"{'='*60}")
        
        filtered_users = []
        checked_count = 0
        filtered_out_trade_ads = 0
        filtered_out_value = 0
        filtered_out_error = 0
        
        for user_id, user_data in global_user_priority:
            checked_count += 1
            username = user_data['username']
            
            if checked_count % 10 == 0:
                print(f"  Sharking check progress: {checked_count}/{len(global_user_priority)} checked, {len(filtered_users)} passed")
            
            # Step 1: Fetch inventory value (using Rolimons values instead of RAP for sharking)
            total_value = self.fetch_player_inventory_value(user_id, use_rolimons_values=True)
            if total_value is None:
                filtered_out_error += 1
                continue
            
            # Check value filter first (cheaper check, avoids rate-limited scrape)
            if total_value > self.sharking_max_user_value:
                filtered_out_value += 1
                continue
            
            # Step 2: Fetch trade ad count (Rolimons scrape - rate limited)
            # Rate limit: 1 request every 5 seconds for Rolimons scraping
            time.sleep(5)
            
            trade_ad_count = self.fetch_player_trade_ad_count(user_id)
            if trade_ad_count is None:
                filtered_out_error += 1
                continue
            
            # Check trade ad count
            if trade_ad_count >= self.sharking_max_trade_ads:
                filtered_out_trade_ads += 1
                continue
            
            # User passed all filters
            print(f"  ✓ {username} passed (Value: {total_value:,}, trade ads: {trade_ad_count})")
            filtered_users.append((user_id, user_data))
            
            # Stop filtering once we have 100 qualified candidates to save time and API limits
            if len(filtered_users) >= 100:
                print(f"\n  Reached target of 100 qualified candidates. Stopping filter early.")
                break
        
        autofilled_count = 0
        if len(filtered_users) < 100:
            current_filtered_ids = {u_id for u_id, _ in filtered_users}
            for user_id, user_data in global_user_priority:
                if len(filtered_users) >= 100:
                    break
                if user_id not in current_filtered_ids:
                    filtered_users.append((user_id, user_data))
                    autofilled_count += 1
            if autofilled_count > 0:
                print(f"\n  Autofilled {autofilled_count} remaining slots with newest normal owners.")
        
        print(f"\nSharking filter results:")
        print(f"  Checked: {checked_count}")
        print(f"  Passed (Shark): {len(filtered_users) - autofilled_count}")
        if autofilled_count > 0:
            print(f"  Autofilled (Normal): {autofilled_count}")
        print(f"  Filtered (trade ads >= {self.sharking_max_trade_ads}): {filtered_out_trade_ads}")
        print(f"  Filtered (RAP value > {self.sharking_max_user_value:,}): {filtered_out_value}")
        print(f"  Filtered (error/privacy): {filtered_out_error}")
        
        webhook_msg = (
            f"🦈 **Sharking Mode Filter Complete**\n"
            f"Checked: {checked_count} | Passed (Shark): {len(filtered_users) - autofilled_count}\n"
        )
        if autofilled_count > 0:
            webhook_msg += f"Autofilled (Normal): {autofilled_count}\n"
        webhook_msg += f"Filtered out - Trade ads: {filtered_out_trade_ads} | Value: {filtered_out_value} | Error: {filtered_out_error}"
        
        self.send_discord_webhook(webhook_msg)
        
        return filtered_users


    def cleanup_old_cache_files(self):
        """Delete cache files older than 1 hour on startup"""
        import glob
        current_time = time.time()
        deleted_count = 0
        
        try:
            # Find all owners cache files
            cache_files = glob.glob("caches/item caches/owners_cache_*.json")
            
            for cache_file in cache_files:
                try:
                    # Check if file is older than 1 hour
                    file_age = current_time - os.path.getmtime(cache_file)
                    if file_age > 3600:  # 1 hour = 3600 seconds
                        os.remove(cache_file)
                        deleted_count += 1
                        print(f"Deleted expired cache file: {cache_file}")
                except (OSError, FileNotFoundError) as e:
                    print(f"Error processing cache file {cache_file}: {e}")
                    continue
            
            if deleted_count > 0:
                print(f"Cleaned up {deleted_count} expired cache files")
            else:
                print("No expired cache files found")
                
        except Exception as e:
            print(f"Error during cache cleanup: {e}")

    def handle_2fa_challenge(self, original_response, payload, target_username):
        if self.opt_secret is None:
            print("2FA challenge encountered, but no OPT secret provided.")
            return False
        if 'rblx-challenge-type' not in original_response.headers or original_response.headers['rblx-challenge-type'] != 'twostepverification':
            print(f"No 2FA challenge required or unexpected challenge type for {target_username}: {original_response.headers.get('rblx-challenge-type')}")
            return False
        
        challenge_id = original_response.headers.get('rblx-challenge-id')
        if not challenge_id:
            print(f"No challenge ID provided in response headers for {target_username}.")
            return False

        # Decode rblx-challenge-metadata
        try:
            metadata = json.loads(base64.b64decode(original_response.headers.get('rblx-challenge-metadata')).decode('utf-8'))
            metadata_challenge_id = metadata.get('challengeId')
            action_type = metadata.get('actionType', 'Generic')
            print(f"2FA required for {target_username}")
            
            # If there's a mismatch, retry with fresh challenge
            if metadata_challenge_id != challenge_id:
                print(f"2FA challenge ID mismatch for {target_username} (header: {challenge_id}, metadata: {metadata_challenge_id})")
                print(f"Getting fresh challenge for {target_username}...")
                
                # Refresh CSRF token
                self.x_csrf_token = self.get_csrf_token()
                if not self.x_csrf_token:
                    print(f"2FA failed for {target_username}: Could not refresh X-CSRF-TOKEN.")
                    return False
                
                # Wait for new TOTP window (up to 30 seconds for a fresh code)
                time.sleep(2)
                
                # Make new trade request to get fresh challenge
                trade_url = 'https://trades.roblox.com/v1/trades/send'
                trade_headers = {
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                    'X-CSRF-TOKEN': self.x_csrf_token
                }
                
                session = requests.Session()
                session.cookies['.ROBLOSECURITY'] = self.roblox_cookie
                
                retry_response = session.post(trade_url, data=json.dumps(payload), headers=trade_headers)
                if retry_response.status_code != 403 or 'rblx-challenge-id' not in retry_response.headers:
                    print(f"2FA retry failed for {target_username}: {retry_response.status_code} - {retry_response.text}")
                    return False
                
                # Get new challenge details
                challenge_id = retry_response.headers.get('rblx-challenge-id')
                try:
                    metadata = json.loads(base64.b64decode(retry_response.headers.get('rblx-challenge-metadata')).decode('utf-8'))
                    metadata_challenge_id = metadata.get('challengeId')
                    action_type = metadata.get('actionType', 'Generic')
                    print(f"2FA retry for {target_username}: New challenge ID {metadata_challenge_id}")
                except Exception as e:
                    print(f"2FA retry for {target_username}: Failed to decode rblx-challenge-metadata: {e}")
                    metadata_challenge_id = challenge_id
                    action_type = 'Generic'
        except Exception as e:
            print(f"2FA for {target_username}: Failed to decode rblx-challenge-metadata: {e}")
            metadata_challenge_id = challenge_id
            action_type = 'Generic'

        # Create a new session for 2FA
        session = requests.Session()
        session.cookies['.ROBLOSECURITY'] = self.roblox_cookie
        
        # Refresh CSRF token
        self.x_csrf_token = self.get_csrf_token()
        if not self.x_csrf_token:
            print(f"2FA failed for {target_username}: Could not refresh X-CSRF-TOKEN.")
            return False

        # Step 1: TWOSTEP - Verify 2FA code (generate fresh TOTP)
        start_time = time.time()
        otp = pyotp.TOTP(self.opt_secret).now()
        print(f"2FA for {target_username}: Generated fresh TOTP {otp}")
        
        twostep_url = f"https://twostepverification.roblox.com/v1/users/{self.your_user_id}/challenges/authenticator/verify"
        twostep_payload = {
            "challengeId": metadata_challenge_id,
            "actionType": action_type,
            "code": otp
        }
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'X-CSRF-TOKEN': self.x_csrf_token
        }
        
        print(f"2FA for {target_username}: Sending TWOSTEP with TOTP {otp} and challenge ID {metadata_challenge_id}")
        twostep_response = session.post(twostep_url, json=twostep_payload, headers=headers)
        
        if twostep_response.status_code != 200:
            # Handle invalid challenge ID error with one retry
            if twostep_response.status_code == 400 and "Invalid challenge ID" in twostep_response.text:
                print(f"2FA failed for {target_username} at TWOSTEP: Invalid challenge ID, retrying once...")
                
                # Wait for potential new TOTP window
                elapsed = time.time() - start_time
                if elapsed < 30:
                    wait_time = min(5, 30 - elapsed)  # Wait up to 5 seconds, but not past TOTP window
                    print(f"Waiting {wait_time:.1f} seconds for fresh TOTP window...")
                    time.sleep(wait_time)
                
                # Generate new TOTP
                otp = pyotp.TOTP(self.opt_secret).now()
                print(f"2FA retry for {target_username}: New TOTP {otp} (after {time.time() - start_time:.1f}s)")
                
                # Refresh CSRF and retry
                self.x_csrf_token = self.get_csrf_token()
                if not self.x_csrf_token:
                    print(f"2FA retry failed for {target_username}: Could not refresh X-CSRF-TOKEN.")
                    return False
                
                headers['X-CSRF-TOKEN'] = self.x_csrf_token
                twostep_payload["code"] = otp
                
                twostep_response = session.post(twostep_url, json=twostep_payload, headers=headers)
                if twostep_response.status_code != 200:
                    print(f"2FA retry failed for {target_username} at TWOSTEP: {twostep_response.status_code} - {twostep_response.text}")
                    return False
            else:
                print(f"2FA failed for {target_username} at TWOSTEP: {twostep_response.status_code} - {twostep_response.text}")
                return False

        # Step 2: CONTINUE - Submit verification token
        verification_token = twostep_response.json().get('verificationToken')
        if not verification_token:
            print(f"2FA failed for {target_username}: No verification token received.")
            return False
        
        challenge_metadata = {
            'verificationToken': verification_token,
            'rememberDevice': False,
            'challengeId': metadata_challenge_id,
            'actionType': action_type
        }
        metadata_json = json.dumps(challenge_metadata).replace(" ", "")
        metadata_base64 = base64.b64encode(metadata_json.encode('utf-8')).decode('utf-8')
        
        continue_url = 'https://apis.roblox.com/challenge/v1/continue'
        continue_payload = {
            'challengeId': challenge_id,
            'challengeMetadata': metadata_json,
            'challengeType': 'twostepverification'
        }
        
        headers['X-CSRF-TOKEN'] = self.x_csrf_token  # Ensure latest CSRF token
        continue_response = session.post(continue_url, json=continue_payload, headers=headers)
        
        if continue_response.status_code != 200:
            print(f"2FA failed for {target_username} at CONTINUE: {continue_response.status_code} - {continue_response.text}")
            return False

        # Step 3: TRADE - Resend trade with 2FA headers
        trade_headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'X-CSRF-TOKEN': self.x_csrf_token,
            'rblx-challenge-type': 'twostepverification',
            'rblx-challenge-id': challenge_id,
            'rblx-challenge-metadata': metadata_base64
        }
        
        trade_url = 'https://trades.roblox.com/v1/trades/send'
        trade_response = session.post(trade_url, data=json.dumps(payload), headers=trade_headers)
        
        if trade_response.status_code == 200:
            data = trade_response.json()
            trade_id = data.get('id')
            print(f"Trade sent after 2FA to {target_username}: Trade ID {trade_id}")
            return True
        elif trade_response.status_code == 429:
            print(f"Rate limited (429) for {target_username} during 2FA: {trade_response.text}")
            print("Too many trade requests. Waiting 15 seconds before reattempting...")
            time.sleep(15)
            return "TOO_MANY_REQUESTS"
        else:
            try:
                error_data = trade_response.json()
                if 'errors' in error_data:
                    for error in error_data['errors']:
                        if error.get('code') == 14 and 'too many trade requests' in error.get('message', '').lower():
                            print(f"2FA failed for {target_username} at TRADE: {trade_response.status_code} - {trade_response.text}")
                            return "TRADE_LIMIT"
            except (json.JSONDecodeError, KeyError):
                pass
            print(f"2FA failed for {target_username} at TRADE: {trade_response.status_code} - {trade_response.text}")
            return False

    def send_trade(self, target_user_id, target_username, target_uaids, trade_type):
        user_id_str = str(target_user_id)
        trade_type_number = trade_type
        
        if self.only_one_trade_per_tradegroup:
            current_group, _ = self.parse_trade_group(trade_type_number)
            prior = self.sent_trades.get(user_id_str, [])
            for prev in prior:
                prev_group, _ = self.parse_trade_group(prev)
                if prev_group == current_group:
                    print(f"Already sent a trade in group {current_group} to {target_username}")
                    return False
        # Check if we've already sent this trade type to this user
        if user_id_str in self.sent_trades and trade_type_number in self.sent_trades[user_id_str]:
            print(f"Already sent trade #{trade_type_number} ({trade_type}) to {target_username}")
            return False
            
        # Get offering items for this trade type's config
        trade_type_info = next((t for t in self.trade_types if t['type'] == trade_type), None)
        if not trade_type_info:
            print(f"Trade type {trade_type} not found")
            return False
        
        config_name = trade_type_info['config_name']
        offering_items = self.trade_configs[config_name]['offering_items']
        offer_robux = self.trade_configs[config_name].get('offering_robux', 0)
        req_robux = self.trade_configs[config_name].get('required_robux', 0)
        
        user_offer_uaids = []
        for asset_id, uaids in self.user_uaids.items():
            if asset_id in offering_items:
                name = offering_items[asset_id].get('name', str(asset_id))
                required_qty = offering_items[asset_id].get('qty', 0)
                if len(uaids) < required_qty:
                    print(f"Insufficient UAIDs for {name}")
                    return False
                available = [u for u in uaids if u not in self.uaid_on_hold_blacklist]
                if len(available) < required_qty:
                    print(f"Insufficient non-blacklisted UAIDs for {name} (need {required_qty}, have {len(available)} available)")
                    return False
                chosen = available[:required_qty]
                user_offer_uaids.extend(chosen)
                
                # Cycle the uaids so the next trade uses the next available ones
                self.user_uaids[asset_id] = available[required_qty:] + chosen + [u for u in uaids if u in self.uaid_on_hold_blacklist]
        
        if not user_offer_uaids:
            print("No UAIDs for your items.")
            return False
            
        payload = {
            "offers": [
                {
                    "userId": self.your_user_id,
                    "userAssetIds": user_offer_uaids,
                    "robux": offer_robux
                },
                {
                    "userId": target_user_id,
                    "userAssetIds": target_uaids,
                    "robux": req_robux
                }
            ]
        }
        url = 'https://trades.roblox.com/v1/trades/send'
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'X-CSRF-TOKEN': self.x_csrf_token
        }
        try:
            response = self.roblox_session.post(url, data=json.dumps(payload), headers=headers)
            if response.status_code == 200:
                data = response.json()
                trade_id = data.get('id')
                
                if user_id_str not in self.sent_trades:
                    self.sent_trades[user_id_str] = []
                self.sent_trades[user_id_str].append(trade_type)
                self.save_sent_trades()
                
                print(f"Trade {trade_type} sent to {target_username} (Trade ID: {trade_id})")
                return True
            elif response.status_code == 429:
                    print(f"Rate limited (429) for {target_username}: {response.text}")
                    print("Too many trade requests. Waiting 15 seconds before reattempting...")
                    time.sleep(15)
                    return "TOO_MANY_REQUESTS"
            elif response.status_code in [401, 403]:
                result = self.handle_2fa_challenge(response, payload, target_username)
                if result == True:
                    if user_id_str not in self.sent_trades:
                        self.sent_trades[user_id_str] = []
                    self.sent_trades[user_id_str].append(trade_type)
                    self.save_sent_trades()
                    return True
                if result == "TOO_MANY_REQUESTS":
                    return "TOO_MANY_REQUESTS"
                if result == "TRADE_LIMIT":
                    return "TRADE_LIMIT"
                otp = pyotp.TOTP(self.opt_secret).now()
                print(f"Trade retry for {target_username}: Regenerated TOTP {otp}")
                self.x_csrf_token = self.get_csrf_token()
                if not self.x_csrf_token:
                    return False
                headers['X-CSRF-TOKEN'] = self.x_csrf_token
                retry_response = self.roblox_session.post(url, data=json.dumps(payload), headers=headers)
                if retry_response.status_code == 200:
                    data = retry_response.json()
                    trade_id = data.get('id')
                    if user_id_str not in self.sent_trades:
                        self.sent_trades[user_id_str] = []
                    self.sent_trades[user_id_str].append(trade_type)
                    self.save_sent_trades()
                    print(f"Trade {trade_type} sent to {target_username} after retry (Trade ID: {trade_id})")
                    return True
                elif retry_response.status_code == 429:
                    print(f"Rate limited (429) for {target_username} on retry: {retry_response.text}")
                    print("Too many trade requests. Retrying...")
                    return "TOO_MANY_REQUESTS"
                elif retry_response.status_code in [401, 403]:
                    rr_result = self.handle_2fa_challenge(retry_response, payload, target_username)
                    if rr_result == True:
                        if user_id_str not in self.sent_trades:
                            self.sent_trades[user_id_str] = []
                        self.sent_trades[user_id_str].append(trade_type)
                        self.save_sent_trades()
                        return True
                    return rr_result if rr_result in ("TOO_MANY_REQUESTS", "TRADE_LIMIT") else False
                else:
                    try:
                        retry_error_data = retry_response.json()
                        if 'errors' in retry_error_data:
                            for error in retry_error_data['errors']:
                                if error.get('code') == 22 and 'privacy settings' in error.get('message', '').lower():
                                    print(f"Skipping {target_username} (retry): User's privacy settings are too strict to allow trading")
                                    if user_id_str not in self.sent_trades:
                                        self.sent_trades[user_id_str] = []
                                    self.sent_trades[user_id_str].append(trade_type)
                                    self.save_sent_trades()
                                    return False
                                if error.get('code') == 24 and 'on hold' in error.get('message', '').lower():
                                    print(f"Trade failed for {target_username}: Items are on hold")
                                    return False
                                if error.get('code') == 14 and 'too many trade requests' in error.get('message', '').lower():
                                    print(f"Trade failed for {target_username}: {retry_response.text}")
                                    return "TRADE_LIMIT"
                    except (json.JSONDecodeError, KeyError):
                        pass
                    return False
            else:
                try:
                    error_data = response.json()
                    if 'errors' in error_data:
                        for error in error_data['errors']:
                            if error.get('code') == 22 and 'privacy settings' in error.get('message', '').lower():
                                print(f"Skipping {target_username}: User's privacy settings are too strict to allow trading")
                                if user_id_str not in self.sent_trades:
                                    self.sent_trades[user_id_str] = []
                                self.sent_trades[user_id_str].append(trade_type)
                                self.save_sent_trades()
                                return False
                            if error.get('code') == 24 and 'on hold' in error.get('message', '').lower():
                                print(f"Trade failed for {target_username}: Items are on hold")
                                return False
                            if error.get('code') == 14 and 'too many trade requests' in error.get('message', '').lower():
                                print(f"Trade failed for {target_username}: {response.text}")
                                return "TRADE_LIMIT"
                except (json.JSONDecodeError, KeyError):
                    pass
                otp = pyotp.TOTP(self.opt_secret).now()
                self.x_csrf_token = self.get_csrf_token()
                if not self.x_csrf_token:
                    return False
                headers['X-CSRF-TOKEN'] = self.x_csrf_token
                retry_response = self.roblox_session.post(url, data=json.dumps(payload), headers=headers)
                if retry_response.status_code == 200:
                    data = retry_response.json()
                    trade_id = data.get('id')
                    
                    if user_id_str not in self.sent_trades:
                        self.sent_trades[user_id_str] = []
                    self.sent_trades[user_id_str].append(trade_type)
                    self.save_sent_trades()
                    
                    print(f"Trade {trade_type} sent to {target_username} after retry (Trade ID: {trade_id})")
                    return True
                elif retry_response.status_code == 429:
                    print(f"Rate limited (429) for {target_username} on retry: {retry_response.text}")
                    print("Too many trade requests. Waiting 15 seconds before reattempting...")
                    time.sleep(15)
                    return "TOO_MANY_REQUESTS"
                elif retry_response.status_code in [401, 403]:
                    rr2_result = self.handle_2fa_challenge(retry_response, payload, target_username)
                    if rr2_result == True:
                        if user_id_str not in self.sent_trades:
                            self.sent_trades[user_id_str] = []
                        self.sent_trades[user_id_str].append(trade_type)
                        self.save_sent_trades()
                        return True
                    return rr2_result if rr2_result in ("TOO_MANY_REQUESTS", "TRADE_LIMIT") else False
                else:
                    try:
                        retry_error_data = retry_response.json()
                        if 'errors' in retry_error_data:
                            for error in retry_error_data['errors']:
                                if error.get('code') == 22 and 'privacy settings' in error.get('message', '').lower():
                                    print(f"Skipping {target_username} (retry): User's privacy settings are too strict to allow trading")
                                    if user_id_str not in self.sent_trades:
                                        self.sent_trades[user_id_str] = []
                                    self.sent_trades[user_id_str].append(trade_type)
                                    self.save_sent_trades()
                                    return False
                                if error.get('code') == 24 and 'on hold' in error.get('message', '').lower():
                                    print(f"Trade failed for {target_username}: Items are on hold")
                                    return False
                                if error.get('code') == 14 and 'too many trade requests' in error.get('message', '').lower():
                                    print(f"Trade failed for {target_username}: {retry_response.text}")
                                    return "TRADE_LIMIT"
                    except (json.JSONDecodeError, KeyError):
                        pass
                    return False
        except Exception as e:
            # Suppress verbose error logging for individual trade failures
            return False

    def run(self, max_trades_sent=None):  # Runs once then exits
        print("Starting trading bot...")
        self.send_discord_webhook("🚀 **Trade Bot Started**\nInitializing run...")
        
        # Count unique trade groups
        trade_groups = set()
        for trade_type in self.trade_types:
            group, _ = self.parse_trade_group(trade_type['type'])
            trade_groups.add(group)
        print(f"Found {len(trade_groups)} unique trade group(s): {', '.join(sorted(trade_groups))}")
        
        total_trades = sum(len(trade_types) for trade_types in self.sent_trades.values())
        print(f"Loaded {total_trades} previously sent trades across {len(self.sent_trades)} users from {self.sent_trades_file}")
        if max_trades_sent is not None:
            print(f"Max trades limit set to: {max_trades_sent}")
        total_sent_this_run = 0
        consecutive_too_many_requests = 0
        consecutive_trade_limit = 0
        
        try:
            all_candidates = self.find_candidates()
            
            # Get global user priority list (sorted by oldest owned item - youngest oldest first)
            # This also writes users.txt
            global_user_priority = self.get_global_user_priority(all_candidates)
            
            # Count total candidates
            total_candidates = len(global_user_priority)
            summary_msg = f"✅ **Candidates Found**\nFound {total_candidates} users to process."
            self.send_discord_webhook(summary_msg)
            
            # Sharking mode filter (runs before timer notification but after timer started)
            if self.sharking_mode:
                global_user_priority = self.apply_sharking_filter(global_user_priority, all_candidates)
                # Write updated users.txt after filtering
                self._write_users_txt(global_user_priority, header="Sharking mode filtered users (sorted by oldest owned item - youngest oldest first)")
            
            # Wait after finding users / writing users.txt, before sending trades
            if self.start_time_delay > 0:
                elapsed_minutes = (time.time() - self.script_start_time) / 60
                remaining_delay = max(0, self.start_time_delay - elapsed_minutes)
                if remaining_delay > 0:
                    print(f"Waiting {remaining_delay:.1f} more minutes before sending trades (Total delay: {self.start_time_delay} mins)...")
                    time.sleep(remaining_delay * 60)
                else:
                    print(f"Startup delay of {self.start_time_delay} minutes already passed during initialization.")
            
            # Process users in global priority order
            for i, (user_id, user_data) in enumerate(global_user_priority, 1):
                try:
                    username = user_data['username']
                    oldest_days = user_data['oldest_days']
                    available_trade_types = user_data['trade_types']
                    
                    print(f"\nProcessing user {i}/{len(global_user_priority)}: {username} (oldest item: {oldest_days:.1f} days)")
                    
                    # Track which trade groups we've successfully sent to this user in this run
                    sent_groups_this_user = set()
                    
                    # Process each available trade type for this user
                    for trade_type_name in available_trade_types:
                        
                        # Skip if we've already sent a trade in this group during this user's processing
                        if self.only_one_trade_per_tradegroup:
                            current_group, _ = self.parse_trade_group(trade_type_name)
                            if current_group in sent_groups_this_user:
                                continue
                        
                        # Get candidate info for this trade type
                        if user_id in all_candidates[trade_type_name]['candidates']:
                            candidate_info = all_candidates[trade_type_name]['candidates'][user_id]
                            trade_type_desc = all_candidates[trade_type_name]['trade_type']['description']
                            
                            print(f"  Sending {trade_type_name}: {trade_type_desc}")
                            
                            trade_result = self.send_trade(user_id, username, candidate_info['uaids'], trade_type_name)
                            if trade_result == True:
                                total_sent_this_run += 1
                                consecutive_too_many_requests = 0  # Reset too many requests counter on successful trade
                                
                                # Check if we've reached the max trades limit
                                if max_trades_sent is not None and total_sent_this_run >= max_trades_sent:
                                    print(f"\nReached max trades limit ({max_trades_sent}). Stopping trade bot.")
                                    self.send_discord_webhook(f"🛑 **Trade Cap Reached**\nSent {total_sent_this_run} trades (limit: {max_trades_sent}). Bot stopping.")
                                    return
                                
                                # Track the sent group so we don't send another trade in the same group
                                if self.only_one_trade_per_tradegroup:
                                    current_group, _ = self.parse_trade_group(trade_type_name)
                                    sent_groups_this_user.add(current_group)


                            elif trade_result == "TOO_MANY_REQUESTS":
                                # Loop to keep retrying until success or different failure
                                max_retry_attempts = 10
                                retry_attempt = 0
                                
                                while trade_result == "TOO_MANY_REQUESTS" and retry_attempt < max_retry_attempts:
                                    retry_attempt += 1
                                    consecutive_too_many_requests += 1
                                    print(f"  Too many requests error #{consecutive_too_many_requests} for {username} (retry {retry_attempt}/{max_retry_attempts})")
                                    
                                    # Increase wait time on consecutive rate limits (15s, 20s, 25s, etc.)
                                    wait_time = 15 + (retry_attempt - 1) * 5
                                    print(f"  Waiting {wait_time} seconds before retrying...")
                                    time.sleep(wait_time)
                                    
                                    # Retry the same trade
                                    print(f"  Retrying {trade_type_name} for {username}...")
                                    trade_result = self.send_trade(user_id, username, candidate_info['uaids'], trade_type_name)
                                
                                # Check if the retry loop succeeded
                                if trade_result == True:
                                    total_sent_this_run += 1
                                    consecutive_too_many_requests = 0
                                    consecutive_trade_limit = 0
                                    
                                    # Check if we've reached the max trades limit
                                    if max_trades_sent is not None and total_sent_this_run >= max_trades_sent:
                                        print(f"\nReached max trades limit ({max_trades_sent}). Stopping trade bot.")
                                        return
                                elif trade_result == "TOO_MANY_REQUESTS":
                                    print(f"  Giving up on {username} after {max_retry_attempts} rate limit retries")
                            elif trade_result == "TRADE_LIMIT":
                                consecutive_trade_limit += 1
                                print(f"  Trade limit error #{consecutive_trade_limit} encountered")
                                if consecutive_trade_limit >= 2:
                                    print("  Trade limit reached twice consecutively. Exiting.")
                                    self.send_discord_webhook(f"⚠️ **Trade Limit Hit**\nEncountered trade limits twice consecutively. Bot stopping.\nTotal sent this run: {total_sent_this_run}")
                                    return
                            
                            # Small delay between trade types for the same user
                            time.sleep(self.delay_between_trade_types)
                    
                    # Adaptive delay between users
                    if i < len(global_user_priority):  # Don't sleep after the last user
                        time.sleep(self.delay_between_users)

                except Exception as e:
                    print(f"Error processing user {user_id}: {e}")
                    import traceback
                    traceback.print_exc()
                    continue
            
            print("\nFinished processing all users.")
            self.send_discord_webhook(f"🏁 **Run Finished**\nProcessed all {len(global_user_priority)} candidates.\nTotal trades sent: {total_sent_this_run}")
            
        except KeyboardInterrupt:
            print("\nBot stopped by user.")
            self.send_discord_webhook("🛑 **Bot Stopped**\nUser manually stopped the bot.")
        except Exception as e:
            print(f"Error in run loop: {e}")
            self.send_discord_webhook(f"🚨 **Critical Error**\nAn unexpected error occurred in the main loop:\n```{str(e)}```")
            import traceback
            traceback.print_exc()

def load_trade_configs_from_google_sheets(sheet_id, sheet_name=None, sheet_gid=None):
    if not sheet_id or not sheet_id.strip():
        return {}
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=tsv"
    if sheet_gid:
        url += f"&gid={sheet_gid}"
    try:
        resp = requests.get(url)
        if resp.status_code != 200 or resp.text.lstrip().startswith('<'):
            return {}
        lines = resp.text.splitlines()
        first = True
        configs = {}
        for line in lines:
            row = [c for c in line.split('\t')]
            if not row or all(not (c or '').strip() for c in row):
                continue
            if first:
                first = False
                hdr = [c.strip().lower() for c in row[:3]]
                if any(h in ('name','offer','require') for h in hdr):
                    print("Skipping header row from Google Sheets")
                    continue
            if len(row) >= 3:
                name = row[0].strip()
                offer = row[1].strip()
                req = row[2].strip()
                if not name or (not offer and not req):
                    continue
                offer = re.sub(r'[\u00A0\u200B]', ' ', offer)
                req = re.sub(r'[\u00A0\u200B]', ' ', req)
                offering_items = {}
                required_items = {}
                offering_robux = 0
                required_robux = 0
                for m in re.finditer(r'robux\s*[:x]?\s*(\d+)', offer, re.IGNORECASE):
                    offering_robux += int(m.group(1))
                for m in re.finditer(r'robux\s*[:x]?\s*(\d+)', req, re.IGNORECASE):
                    required_robux += int(m.group(1))
                offer_clean = re.sub(r'robux\s*[:x]?\s*\d+', '', offer, flags=re.IGNORECASE)
                req_clean = re.sub(r'robux\s*[:x]?\s*\d+', '', req, flags=re.IGNORECASE)
                for m in re.finditer(r'(\d+)\s*(?:[x:]\s*(\d+))?', offer_clean):
                    aid = int(m.group(1))
                    qty = int(m.group(2)) if m.group(2) else 1
                    offering_items[aid] = {'qty': qty}
                for m in re.finditer(r'(\d+)\s*(?:[x:]\s*(\d+))?', req_clean):
                    aid = int(m.group(1))
                    qty = int(m.group(2)) if m.group(2) else 1
                    required_items[aid] = qty
                if offering_items or required_items or offering_robux or required_robux:
                    configs[name] = {'offering_items': offering_items, 'required_items': required_items, 'offering_robux': offering_robux, 'required_robux': required_robux}
        return configs
    except Exception:
        return {}

# Usage
if __name__ == "__main__":
    # INSERT YOUR ROBLOX COOKIE HERE
    ROBLOX_COOKIE = ""

    # INSERT YOUR 2FA OTP SECRET HERE (required for trading)
    OPT_SECRET = ""  # Replace with your 2FA secret

    # =============================================================================
    # CONFIGURATION OPTIONS
    # =============================================================================
    
    # Google Sheets Configuration
    GOOGLE_SHEETS_SHEET_ID = ""
    GOOGLE_SHEETS_SHEET_NAME = ""
    GOOGLE_SHEETS_SHEET_GID = None  # Set to the sheet's gid to target a specific tab
    
    # Trading Options
    ONLY_ONE_TRADE_PER_TRADEGROUP = True
    
    # Max Trades Limit (set to None for unlimited, or a number to stop after that many successful trades)
    MAX_TRADES_SENT = 80 # Example: 10 to stop after 10 trades, None for unlimited
    
    # Startup Delay (in minutes)
    START_TIME_DELAY_MINUTES = 240
    
    # Filter Options
    OWNED_SINCE_MIN_DAYS = 2  # Minimum days user must have owned the item
    OWNED_SINCE_MAX_DAYS = 90 # Maximum days user must have owned the item
    LAST_ONLINE_MAX_DAYS = 14 # Max days since user was last online
    
    # Delays (seconds)
    DELAY_BETWEEN_TRADE_TYPES_SECONDS = 1
    DELAY_BETWEEN_USERS_SECONDS = 5
    
    # Discord Configuration
    DISCORD_WEBHOOK_URL = "" # Paste your Discord Webhook URL here
    
    # Sharking Mode Configuration
    SHARKING_MODE = False  # Set to True to enable sharking mode
    SHARKING_MAX_TRADE_ADS = 100  # 10, 100, or 1000 - filters out users who have created this many trade ads
    SHARKING_MAX_USER_VALUE = 200000  # Maximum total inventory value of users to trade with
    ROLIMONS_ROLI_DATA = "REDACTED_CREDENTIAL"
    ROLIMONS_ROLI_VERIFICATION = "REDACTED_CREDENTIAL"
    
    # =============================================================================
    
    # Load trade configurations from Google Sheets
    TRADE_CONFIGS = {}
    if GOOGLE_SHEETS_SHEET_ID:
        sheet_configs = load_trade_configs_from_google_sheets(GOOGLE_SHEETS_SHEET_ID, GOOGLE_SHEETS_SHEET_NAME, GOOGLE_SHEETS_SHEET_GID)
        if sheet_configs:
            TRADE_CONFIGS = sheet_configs
            print(f"Loaded {len(sheet_configs)} trade configurations from Google Sheets")
        else:
            print("Warning: No trade configurations loaded from Google Sheets. Please check your sheet ID and name.")
    else:
        print("Error: GOOGLE_SHEETS_SHEET_ID is required. Please set it in the configuration section.")
    
    if not TRADE_CONFIGS:
        print("Error: No trade configurations available. Cannot start bot.")
    else:
        bot = RobloxTradingBot(
            ROBLOX_COOKIE,
            OPT_SECRET,
            TRADE_CONFIGS,
            only_one_trade_per_tradegroup=ONLY_ONE_TRADE_PER_TRADEGROUP,
            start_time_delay=START_TIME_DELAY_MINUTES,
            owned_min_days=OWNED_SINCE_MIN_DAYS,
            owned_max_days=OWNED_SINCE_MAX_DAYS,
            last_online_days=LAST_ONLINE_MAX_DAYS,
            delay_between_trade_types=DELAY_BETWEEN_TRADE_TYPES_SECONDS,
            delay_between_users=DELAY_BETWEEN_USERS_SECONDS,
            discord_webhook_url=DISCORD_WEBHOOK_URL,
            sharking_mode=SHARKING_MODE,
            sharking_max_trade_ads=SHARKING_MAX_TRADE_ADS,
            sharking_max_user_value=SHARKING_MAX_USER_VALUE,
            rolimons_roli_data=ROLIMONS_ROLI_DATA,
            rolimons_roli_verification=ROLIMONS_ROLI_VERIFICATION
        )
        if bot.your_user_id and bot.user_uaids and bot.x_csrf_token:
            bot.run(max_trades_sent=MAX_TRADES_SENT)
        else:
            print("Setup incomplete.")
    
    # Pause so you can see the output when running from File Explorer
    input("\nPress Enter to exit...")