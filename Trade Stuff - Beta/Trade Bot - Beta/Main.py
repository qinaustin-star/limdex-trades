import requests
import json
import time
import os
import base64
import glob
import traceback
import pyotp
import re
import asyncio
import sys
from collections import defaultdict

# Add the rolimons wrapper to path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rolimons-wrapper-main'))

try:
    import rolimons  # type: ignore[import]
except ImportError:
    raise ImportError(
        "Rolimons wrapper not available. "
        "Ensure rolimons-wrapper-main exists and aiohttp is installed (pip install aiohttp)."
    )

# WARNING: This script automates Roblox trading, which may violate Roblox's Terms of Service.
# Use at your own risk. You are responsible for any account actions or bans.

_TRADE_URL  = 'https://trades.roblox.com/v2/trades/send'
_CACHE_TTL  = 3600  # seconds


# ---------------------------------------------------------------------------
# Google Sheets config loader
# ---------------------------------------------------------------------------

def load_trade_configs_from_google_sheets(sheet_id, sheet_gid=None):
    """Download trade configs from a public Google Sheet (TSV export)."""
    if not sheet_id or not sheet_id.strip():
        return {}
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=tsv"
    if sheet_gid:
        url += f"&gid={sheet_gid}"
    try:
        resp = requests.get(url, timeout=15)
        if resp.status_code != 200 or resp.text.lstrip().startswith('<'):
            return {}
    except Exception as e:
        print(f"Failed to fetch Google Sheet: {e}")
        return {}

    configs = {}
    _WS = re.compile(r'[\u00A0\u200B]')
    _ROBUX = re.compile(r'robux\s*[:x]?\s*(\d+)', re.IGNORECASE)
    _ITEM  = re.compile(r'(\d+)\s*(?:[x:]\s*(\d+))?')

    for i, line in enumerate(resp.text.splitlines()):
        row = line.split('\t')
        if not row or all(not c.strip() for c in row):
            continue
        # Skip header row
        if i == 0 and any(h in ('name', 'offer', 'require') for h in [c.strip().lower() for c in row[:3]]):
            continue
        if len(row) < 3:
            continue
        name, offer, req = row[0].strip(), row[1].strip(), row[2].strip()
        if not name or (not offer and not req):
            continue
        offer = _WS.sub(' ', offer)
        req   = _WS.sub(' ', req)

        offering_robux  = sum(int(m.group(1)) for m in _ROBUX.finditer(offer))
        required_robux  = sum(int(m.group(1)) for m in _ROBUX.finditer(req))
        offer_clean     = _ROBUX.sub('', offer)
        req_clean       = _ROBUX.sub('', req)

        offering_items  = {int(m.group(1)): {'qty': int(m.group(2) or 1)} for m in _ITEM.finditer(offer_clean)}
        required_items  = {int(m.group(1)): int(m.group(2) or 1)          for m in _ITEM.finditer(req_clean)}

        if offering_items or required_items or offering_robux or required_robux:
            configs[name] = {
                'offering_items':  offering_items,
                'required_items':  required_items,
                'offering_robux':  offering_robux,
                'required_robux':  required_robux,
            }
    return configs


# ---------------------------------------------------------------------------
# Main bot class
# ---------------------------------------------------------------------------

class RobloxTradingBot:

    # ---- construction ------------------------------------------------------

    def __init__(self, roblox_cookie, opt_secret=None, trade_configs=None,
                 only_one_trade_per_tradegroup=False, start_time_delay=0,
                 owned_min_days=2, owned_max_days=90, last_online_days=14,
                 delay_between_trade_types=1, delay_between_users=5,
                 discord_webhook_url=None, sharking_mode=False,
                 sharking_max_trade_ads=100,
                 max_user_value_enabled=False, max_user_value=500_000,
                 cloud_api_key="",
                 rolimons_roli_data="", rolimons_roli_verification=""):

        os.chdir(os.path.dirname(os.path.abspath(__file__)))

        # Roblox HTTP session
        self.roblox_session = requests.Session()
        self.roblox_cookie  = roblox_cookie
        self.roblox_session.cookies['.ROBLOSECURITY'] = roblox_cookie

        # Cloud API key for Open Cloud V2 inventory endpoint
        self.cloud_api_key = cloud_api_key

        # Rolimons HTTP session
        self.rolimons_session = requests.Session()
        self.rolimons_session.headers.update({
            'User-Agent':      'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36',
            'Accept':          'application/json, text/javascript, */*; q=0.01',
            'Referer':         'https://www.rolimons.com/',
            'sec-ch-ua':       '"Not:A-Brand";v="99", "Google Chrome";v="145", "Chromium";v="145"',
            'sec-ch-ua-mobile':   '?0',
            'sec-ch-ua-platform': '"Windows"',
        })
        if rolimons_roli_data:
            self.rolimons_session.cookies.set('_RoliData', rolimons_roli_data, domain='.rolimons.com')
        if rolimons_roli_verification:
            self.rolimons_session.cookies.set('_RoliVerification', rolimons_roli_verification, domain='.rolimons.com')

        # Persistent asyncio loop for Rolimons wrapper calls
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)

        # Config
        self.opt_secret                   = opt_secret
        self.trade_configs                = trade_configs or {}
        self.only_one_trade_per_tradegroup = only_one_trade_per_tradegroup
        self.script_start_time            = time.time()
        self.start_time_delay             = start_time_delay
        self.owned_min_days               = owned_min_days
        self.owned_max_days               = owned_max_days
        self.last_online_days             = last_online_days
        self.delay_between_trade_types    = delay_between_trade_types
        self.delay_between_users          = delay_between_users
        self.discord_webhook_url          = discord_webhook_url
        self.sharking_mode                = sharking_mode
        self.sharking_max_trade_ads       = sharking_max_trade_ads
        self.max_user_value_enabled       = max_user_value_enabled
        self.max_user_value               = max_user_value

        # State
        self.x_csrf_token       = self.get_csrf_token()
        self.item_names_cache   = self._load_json_cache('caches/item caches/item_names_cache.json', {})
        self.auto_fetch_item_names()

        # Fetch Rolimons item details for value lookups & limited validation
        self.valid_limited_asset_ids = {}  # {int asset_id: int rap_value}
        self._fetch_rolimons_item_details()

        self.user_ccids             = {}   # {int asset_id: [{'uaid': ..., 'ccid': ...}, ...]}
        self.ccid_on_hold_blacklist = set()
        self.sent_trades_file       = 'caches/sent_trades.json'
        self.sent_trades            = self.load_sent_trades()
        self.owners_memory_cache    = {}  # {int item_id: list[dict]}
        self._cleanup_old_cache_files()

        self.your_user_id           = self.get_user_id()

        if self.opt_secret:
            self.validate_opt_secret()

        self.fetch_user_inventory()
        self.filter_blacklisted_items()
        self.trade_types = self.generate_trade_types()

    def __del__(self):
        try:
            self._loop.close()
        except Exception:
            pass

    # ---- utilities ---------------------------------------------------------

    def _load_json_cache(self, path, default):
        try:
            if os.path.exists(path):
                with open(path, 'r') as f:
                    return json.load(f)
        except Exception as e:
            print(f"Warning: Could not load {path}: {e}")
        return default

    def _save_json_cache(self, path, data):
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            print(f"Warning: Could not save {path}: {e}")

    def _item_name(self, asset_id):
        return self.item_names_cache.get(str(asset_id), str(asset_id))

    def send_discord_webhook(self, content):
        if not self.discord_webhook_url:
            return
        try:
            r = requests.post(self.discord_webhook_url,
                              json={"content": content, "username": ""})
            if r.status_code not in (200, 204):
                print(f"Discord webhook failed: {r.status_code}")
        except Exception as e:
            print(f"Discord webhook error: {e}")

    # ---- Auth --------------------------------------------------------------

    def get_csrf_token(self):
        try:
            r = self.roblox_session.post('https://auth.roblox.com/v2/logout')
            if r.status_code == 403:
                return r.headers.get('x-csrf-token')
            if r.status_code == 401:
                print("Invalid Roblox cookie or session expired.")
        except Exception as e:
            print(f"Error fetching CSRF token: {e}")
        return None

    def get_user_id(self):
        try:
            r = self.roblox_session.get('https://users.roblox.com/v1/users/authenticated')
            if r.status_code == 200:
                return r.json().get('id')
            print(f"Failed to authenticate user (status {r.status_code})")
        except Exception as e:
            print(f"Error fetching user ID: {e}")
        return None

    def validate_opt_secret(self):
        if not re.match(r'^[A-Z2-7]+=*$', self.opt_secret):
            print("OPT_SECRET invalid: not a valid base32 string.")
            return
        try:
            code = pyotp.TOTP(self.opt_secret).now()
            print(f"OPT_SECRET valid: TOTP = {code}")
        except Exception as e:
            print(f"OPT_SECRET invalid: {e}")

    # ---- Item name fetching ------------------------------------------------

    def auto_fetch_item_names(self):
        print("Auto-fetching item names...")
        all_ids = set()
        for cfg in self.trade_configs.values():
            all_ids |= set(cfg.get('offering_items', {}).keys())
            all_ids |= set(cfg.get('required_items', {}).keys())

        ids_to_fetch = [aid for aid in all_ids if str(aid) not in self.item_names_cache]
        cached = len(all_ids) - len(ids_to_fetch)
        print(f"  {len(all_ids)} unique IDs: {cached} cached, {len(ids_to_fetch)} to fetch")

        if not ids_to_fetch:
            print("  All item names found in cache.")
            self._populate_config_names()
            return

        url = "https://catalog.roblox.com/v1/catalog/items/details"
        for i in range(0, len(ids_to_fetch), 100):
            batch = ids_to_fetch[i:i + 100]
            if i > 0:
                time.sleep(1)
            payload = {"items": [{"itemType": "Asset", "id": int(aid)} for aid in batch]}
            for attempt in range(3):
                try:
                    hdrs = {'x-csrf-token': self.x_csrf_token, 'Content-Type': 'application/json'}
                    r = self.roblox_session.post(url, json=payload, headers=hdrs)
                    if r.status_code == 200:
                        for item in r.json().get('data', []):
                            name = item.get('name') or item.get('Name') or str(item.get('id'))
                            self.item_names_cache[str(item['id'])] = name
                        print(f"  ✓ Batch {i // 100 + 1}: {len(batch)} items")
                        break
                    elif r.status_code == 429:
                        time.sleep(5)
                    elif r.status_code == 403 and r.headers.get('x-csrf-token'):
                        self.x_csrf_token = r.headers['x-csrf-token']
                    else:
                        if attempt == 2:
                            print(f"  ✗ Batch {i // 100 + 1} failed: {r.status_code}")
                        time.sleep(1)
                except Exception as e:
                    if attempt == 2:
                        print(f"  ✗ Batch {i // 100 + 1} error: {e}")
                    time.sleep(1)

        self._save_json_cache('caches/item caches/item_names_cache.json', self.item_names_cache)
        self._populate_config_names()

    def _populate_config_names(self):
        """Push cached names into trade config dicts for display purposes."""
        for cfg in self.trade_configs.values():
            for aid, info in cfg.get('offering_items', {}).items():
                if 'name' not in info:
                    info['name'] = self._item_name(aid)

    # ---- Rolimons item details ----------------------------------------------

    def _fetch_rolimons_item_details(self):
        """Fetch all limited item details from Rolimons for value lookups."""
        print("Fetching Rolimons item details...")
        try:
            r = self.rolimons_session.get('https://api.rolimons.com/items/v2/itemdetails',
                                          timeout=15)
            if r.status_code != 200:
                print(f"  Failed to fetch Rolimons item details: {r.status_code}")
                return
            data = r.json()
            if not data.get('success'):
                print("  Rolimons item details response was not successful.")
                return
            items = data.get('items', {})
            updated_names = False
            for asset_id_str, details in items.items():
                # details[2] is the RAP value
                rap = details[2] if len(details) > 2 and details[2] not in (None, -1) else 0
                self.valid_limited_asset_ids[int(asset_id_str)] = rap
                
                # details[0] is the item name
                if details and isinstance(details[0], str) and details[0]:
                    if asset_id_str not in self.item_names_cache:
                        self.item_names_cache[asset_id_str] = details[0]
                        updated_names = True
                        
            if updated_names:
                self._save_json_cache('caches/item caches/item_names_cache.json', self.item_names_cache)
                
            print(f"  Loaded {len(self.valid_limited_asset_ids)} limited items from Rolimons.")
        except Exception as e:
            print(f"  Error fetching Rolimons item details: {e}")

    # ---- Cloud V2 inventory helpers -----------------------------------------

    def _fetch_cloud_v2_inventory(self, user_id: int) -> list[dict]:
        """Fetch a user's full inventory via Cloud V2 API. Returns list of inventory items."""
        all_items = []
        page_token = None
        while True:
            url = f'https://apis.roblox.com/cloud/v2/users/{user_id}/inventory-items?maxPageSize=100&filter=onlyCollectibles=true;inventoryItemAssetTypes=*'
            if page_token:
                url += f'&pageToken={page_token}'
            try:
                r = requests.get(url, headers={'x-api-key': self.cloud_api_key}, timeout=15)
                if r.status_code != 200:
                    print(f"  Cloud V2 inventory error for user {user_id}: {r.status_code} - {r.text[:200]}")
                    break
                data = r.json()

                # Handle long-running operations
                if 'path' in data and not data.get('done', True):
                    operation_path = data['path']
                    print(f"  Long-running inventory operation for user {user_id}. Polling...")
                    max_retries = 10
                    retry_delay = 1
                    for attempt in range(max_retries):
                        time.sleep(retry_delay)
                        poll_url = f"https://apis.roblox.com/cloud/{operation_path}"
                        pr = requests.get(poll_url, headers={'x-api-key': self.cloud_api_key}, timeout=15)
                        if pr.status_code == 200:
                            data = pr.json()
                            if data.get('done'):
                                data = data.get('response', {})
                                break
                        else:
                            print(f"  Polling failed for {user_id} ({pr.status_code})")
                            break
                        retry_delay *= 2
                    else:
                        print(f"  Polling timed out for user {user_id}")
                        break

                for item in data.get('inventoryItems', []):
                    asset_details = item.get('assetDetails')
                    if not asset_details:
                        continue
                    asset_id_str = asset_details.get('assetId')
                    instance_id  = asset_details.get('instanceId')  # This is the UAID
                    collectible  = asset_details.get('collectibleDetails')
                    if not asset_id_str or not instance_id:
                        continue
                    asset_id = int(asset_id_str)
                    # Only include items that are valid limiteds (from Rolimons)
                    if asset_id not in self.valid_limited_asset_ids:
                        continue
                    ccid = None
                    if collectible:
                        ccid = collectible.get('instanceId')
                    all_items.append({
                        'asset_id': asset_id,
                        'uaid':     instance_id,
                        'ccid':     ccid,
                    })
                page_token = data.get('nextPageToken')
                if not page_token:
                    break
            except Exception as e:
                print(f"  Cloud V2 inventory exception for user {user_id}: {e}")
                break
        return all_items

    # ---- Inventory management (CCID-based) ---------------------------------

    def fetch_user_inventory(self):
        """Fetch our own inventory via tradableItems (cookie auth).
        CCIDs are read directly from the response — no Cloud V2 needed for ourselves."""
        if not self.trade_configs:
            print("No trade configurations provided.")
            return

        # Determine max qty needed per offering asset across all configs
        needed: dict[int, int] = {}
        needed_by_name: dict[str, int] = {}
        for cfg in self.trade_configs.values():
            for aid, info in cfg['offering_items'].items():
                needed[aid] = max(needed.get(aid, 0), info.get('qty', 1))
                needed_by_name[self._item_name(aid).lower()] = aid

        print(f"\nFetching your inventory via tradableItems endpoint...")
        cursor = None
        while True:
            url = (f'https://trades.roblox.com/v2/users/{self.your_user_id}'
                   f'/tradableItems?sortBy=CreationTime&sortOrder=2&limit=100')
            if cursor:
                url += f'&cursor={cursor}'
            try:
                r = self.roblox_session.get(url, headers={'accept': 'application/json'})
                if r.status_code != 200:
                    print(f"  tradableItems error: {r.status_code} - {r.text[:200]}")
                    break
                data = r.json()
                for item in data.get('items', []):
                    item_target = item.get('itemTarget', {})
                    asset_id = int(item_target.get('targetId', 0))
                    item_name = item.get('itemName', '')
                    
                    if asset_id not in needed:
                        # Fallback for dynamic heads (faces converted to bundles): the targetId is a Bundle ID.
                        if item_target.get('itemType') == 'Bundle' and item_name.lower() in needed_by_name:
                            asset_id = needed_by_name[item_name.lower()]
                        else:
                            continue
                        
                    for instance in item.get('instances', []):
                        ccid = instance.get('collectibleItemInstanceId')
                        is_on_hold = instance.get('isOnHold', False)
                        
                        if ccid:
                            self.user_ccids.setdefault(asset_id, []).append({
                                'uaid': None, # UAID is not returned in this V2 endpoint
                                'ccid': ccid,
                            })
                            if is_on_hold:
                                self.ccid_on_hold_blacklist.add(ccid)
                                
                cursor = data.get('nextPageCursor')
                if not cursor:
                    break
            except Exception as e:
                print(f"  tradableItems exception: {e}")
                import traceback
                traceback.print_exc()
                break

        for aid, qty in needed.items():
            found = len(self.user_ccids.get(aid, []))
            status = "✓" if found >= qty else "✗"
            print(f"  {status} {self._item_name(aid)}: found {found}, need {qty}")

    def filter_blacklisted_items(self):
        """Remove blacklisted CCIDs from the trade pool."""
        print("\nFiltering blacklisted CCIDs...")
        raw = self._load_json_cache('caches/blacklisted_ccids.json', {'blacklisted_ccids': []})
        blacklisted_ccids = {str(c) for c in raw.get('blacklisted_ccids', [])}

        if not blacklisted_ccids:
            self._save_json_cache('caches/blacklisted_ccids.json', {'blacklisted_ccids': []})
            print("  No blacklisted CCIDs.")
            return

        total_removed = 0
        for aid in list(self.user_ccids):
            before = len(self.user_ccids[aid])
            
            # Keep track of removed CCIDs to print them
            removed_ccids = [e['ccid'] for e in self.user_ccids[aid] if e['ccid'] in blacklisted_ccids]
            
            self.user_ccids[aid] = [e for e in self.user_ccids[aid]
                                    if e['ccid'] not in blacklisted_ccids]
            
            removed = before - len(self.user_ccids[aid])
            if removed:
                ccids_str = ", ".join(f"({c})" for c in removed_ccids)
                print(f"  Removed {removed} blacklisted CCID(s) for {self._item_name(aid)}: {ccids_str}")
                total_removed += removed

        print(f"  Filtered {total_removed} blacklisted CCID(s) total." if total_removed
              else "  No blacklisted CCIDs found in your offering items.")

    def _pick_ccids(self, asset_id: int, qty: int):
        """Return `qty` CCIDs for `asset_id` and rotate the list. Returns None on failure."""
        entries = self.user_ccids.get(asset_id, [])
        available = [e for e in entries if e['ccid'] not in self.ccid_on_hold_blacklist]
        if len(available) < qty:
            return None
        chosen = available[:qty]
        # Rotate: push chosen to back so subsequent trades use different copies
        self.user_ccids[asset_id] = (available[qty:] + chosen
                                     + [e for e in entries if e['ccid'] in self.ccid_on_hold_blacklist])
        return [e['ccid'] for e in chosen]

    # ---- Owner fetching ----------------------------------------------------

    def get_item_owners(self, item_id: int, required_qty: int = 1, max_users: int = None):
        # 1. Check in-memory cache first
        if item_id in self.owners_memory_cache:
            cached_data = self.owners_memory_cache[item_id]
            age = time.time() - cached_data.get('timestamp', 0)
            if age < _CACHE_TTL:
                owners = [o for o in cached_data['owners'] if self._passes_filters(o)]
                return self._apply_max_users(owners, required_qty, max_users)

        # 2. Check disk cache
        cache_file = f"caches/item caches/owners_cache_{item_id}.json"
        cached = self._load_json_cache(cache_file, None)
        if cached:
            age = time.time() - cached.get('timestamp', 0)
            if age < _CACHE_TTL:
                print(f"Using cached data for item {item_id} (age: {age/60:.1f} min)")
                self.owners_memory_cache[item_id] = cached
                owners = [o for o in cached['owners'] if self._passes_filters(o)]
                return self._apply_max_users(owners, required_qty, max_users)
            print(f"Cache expired for item {item_id}, fetching fresh data...")

        try:
            owners = self._fetch_owners_from_rolimons(item_id)
        except Exception as e:
            print(f"API fetch failed for item {item_id}: {e}")
            traceback.print_exc()
            return []

        data = {'timestamp': time.time(), 'owners': owners}
        self.owners_memory_cache[item_id] = data
        self._save_json_cache(cache_file, data)
        print(f"Cached {len(owners)} owners for item {item_id}")

        owners = [o for o in owners if self._passes_filters(o)]
        return self._apply_max_users(owners, required_qty, max_users)

    def _passes_filters(self, owner: dict) -> bool:
        # Support both new float format and old string format (migration)
        if 'days_owned' in owner:
            days_owned = owner['days_owned']
        else:
            days_owned = self._parse_days(owner.get('owned_since', '0 days ago'))
            
        if 'last_online_days' in owner:
            last_online = owner['last_online_days']
        else:
            last_online = self._parse_days(owner.get('last_online', '999 days ago'))
            
        return (last_online <= self.last_online_days
                and self.owned_min_days <= days_owned < self.owned_max_days)

    @staticmethod
    def _apply_max_users(owners, required_qty, max_users):
        if max_users is None:
            return owners
        seen, result = defaultdict(list), []
        for o in owners:
            result.append(o)
            seen[o['user_id']].append(o['uaid'])
            if len(seen[o['user_id']]) >= required_qty and len(seen) >= max_users:
                break
        return result

    def _fetch_owners_from_rolimons(self, item_id: int):
        """Fetch item page from Rolimons with retry on 429."""
        print(f"Fetching owners for item {item_id} via Rolimons...")
        for attempt in range(20):
            try:
                item_data = self._loop.run_until_complete(rolimons.item_info(str(item_id)))
                break
            except Exception as e:
                if "STATUS: 429" in str(e) and attempt < 19:
                    print(f"  Rate limited (attempt {attempt+1}/20). Waiting 0.5s...")
                    time.sleep(0.5)
                else:
                    raise
        else:
            raise RuntimeError(f"Failed to fetch Rolimons data for {item_id} after retries.")

        if not item_data or not item_data.bc_copies_data:
            return []

        now = time.time()
        owners = []
        for bc in item_data.bc_copies_data:
            if bc.owner_id is None:
                continue
            updated_sec  = bc.bc_updated / 1000 if bc.bc_updated > 1e12 else bc.bc_updated
            days_owned   = (now - updated_sec) / 86400
            last_online  = (now - bc.bc_last_online) / 86400 if bc.bc_last_online else 999.0
            owners.append({
                'user_id':    bc.owner_id,
                'username':   bc.owner_name,
                'days_owned':  days_owned,
                'last_online_days': last_online,
                'serial':     bc.bc_serial or "N/A",
                'uaid':       str(bc.bc_uaid),
            })
        print(f"  Rolimons returned {len(owners)} owners for item {item_id}")
        return owners

    @staticmethod
    def _parse_days(text: str) -> float:
        UNITS = {'minute': 1/1440, 'hour': 1/24, 'day': 1,
                 'week': 7, 'month': 30, 'year': 365}
        try:
            parts = text.lower().strip().split()
            if 'ago' in parts:
                num  = float(parts[0])
                unit = parts[1].rstrip('s')
                return num * UNITS.get(unit, 0)
        except Exception:
            pass
        return 0.0

    # ---- Trade type helpers ------------------------------------------------

    def parse_trade_group(self, name: str):
        m = re.match(r'^([A-Za-z]+)(\d+)?', str(name))
        group      = m.group(1) if m else str(name)
        importance = int(m.group(2)) if m and m.group(2) else 10**9
        return group, importance

    def generate_trade_types(self):
        types = []
        for name, cfg in self.trade_configs.items():
            def _desc(items, robux_key):
                parts = []
                for aid, info in items.items() if isinstance(items, dict) else enumerate(items):
                    qty  = (info.get('qty', 1) if isinstance(info, dict) else info)
                    n    = (info.get('name', self._item_name(aid)) if isinstance(info, dict) else self._item_name(aid))
                    parts.append(f"{qty}x {n}" if qty > 1 else n)
                robux = cfg.get(robux_key, 0)
                if robux:
                    parts.append(f"Robux {robux}")
                return " + ".join(parts)

            offer_desc = _desc(cfg['offering_items'], 'offering_robux')
            req_parts  = []
            for aid, qty in cfg['required_items'].items():
                n = self._item_name(aid)
                req_parts.append(f"{qty}x {n}" if qty > 1 else n)
            req_robux = cfg.get('required_robux', 0)
            if req_robux:
                req_parts.append(f"Robux {req_robux}")
            req_desc = ", ".join(req_parts)

            types.append({
                'type':           name,
                'config_name':    name,
                'required_items': cfg['required_items'],
                'description':    f"{name}: {offer_desc} for {req_desc}",
            })

        print(f"Generated {len(types)} trade types:")
        for t in types:
            print(f"  - {t['type']}: {t['description']}")
        return types

    # ---- Candidate finding -------------------------------------------------

    def find_candidates_for_trade_type(self, trade_type: dict) -> dict:
        required = trade_type['required_items']
        single   = (len(required) == 1 and next(iter(required.values())) == 1)

        candidates_set   = None
        all_user_data: dict[int, dict[int, dict]] = {}  # {asset_id: {user_id: {...}}}

        for aid, qty in required.items():
            owners = self.get_item_owners(aid, required_qty=qty,
                                          max_users=100 if single else None)
            # Group copies by user
            by_user = defaultdict(list)
            for o in owners:
                # Support both new float format and old string format
                days = o.get('days_owned')
                if days is None:
                    days = self._parse_days(o.get('owned_since', '0 days ago'))
                
                owned_since_str = o.get('owned_since') or f"{days:.1f} days ago"

                by_user[o['user_id']].append({
                    'days':       days,
                    'username':   o['username'],
                    'uaid':       o['uaid'],
                    'owned_since': owned_since_str,
                })

            eligible = {}
            for uid, copies in by_user.items():
                if len(copies) < qty:
                    continue
                valid = [c for c in copies
                         if self.owned_min_days <= c['days'] < self.owned_max_days]
                if len(valid) < qty:
                    continue
                valid.sort(key=lambda c: c['days'], reverse=True)
                eligible[uid] = {
                    'username':   valid[0]['username'],
                    'uaids':      [c['uaid'] for c in valid[:qty]],
                    'owned_since': valid[0]['owned_since'],
                    'days_owned': valid[0]['days'],
                }

            all_user_data[aid] = eligible
            user_set = set(eligible)
            candidates_set = user_set if candidates_set is None else candidates_set & user_set
            print(f"  Filtered {len(user_set)} users for item {aid} in {trade_type['type']}")

        if candidates_set is None:
            return {}

        final = {}
        for uid in candidates_set:
            uaids, max_days, owned_since, username = [], 0, None, None
            for aid in required:
                ud = all_user_data[aid][uid]
                username = username or ud['username']
                uaids.extend(ud['uaids'])
                if ud['days_owned'] > max_days:
                    max_days    = ud['days_owned']
                    owned_since = ud['owned_since']
            final[uid] = {'username': username, 'uaids': uaids,
                          'days_owned': max_days, 'owned_since': owned_since}

        print(f"Found {len(final)} users for {trade_type['type']}")
        return final

    def find_candidates(self) -> dict:
        all_candidates = {}
        for trade_type in self.trade_types:
            print(f"\nFinding candidates for trade type: {trade_type['type']}")
            all_candidates[trade_type['type']] = {
                'trade_type': trade_type,
                'candidates': self.find_candidates_for_trade_type(trade_type),
            }
            print(f"Found {len(all_candidates[trade_type['type']]['candidates'])} candidates for {trade_type['type']}")
        return all_candidates

    # ---- Global priority ---------------------------------------------------

    def get_global_user_priority(self, all_candidates: dict):
        user_map: dict = {}
        for tt_name, td in all_candidates.items():
            for uid, info in td['candidates'].items():
                if uid not in user_map:
                    user_map[uid] = {'username': info['username'],
                                     'oldest_days': info['days_owned'],
                                     'all_trade_types': []}
                user_map[uid]['oldest_days'] = max(user_map[uid]['oldest_days'], info['days_owned'])
                user_map[uid]['all_trade_types'].append(tt_name)

        sent_groups_cache: dict[str, set] = {}

        def _sent_groups(uid_str):
            if uid_str not in sent_groups_cache:
                sent_groups_cache[uid_str] = {
                    self.parse_trade_group(t)[0]
                    for t in self.sent_trades.get(uid_str, [])
                    if t != '*'
                }
            return sent_groups_cache[uid_str]

        filtered = {}
        for uid, data in user_map.items():
            uid_str     = str(uid)
            sent        = set(self.sent_trades.get(uid_str, []))
            available   = [t for t in data['all_trade_types']
                           if '*' not in sent and t not in sent]

            if self.only_one_trade_per_tradegroup:
                done_groups = _sent_groups(uid_str)
                available   = [t for t in available
                               if self.parse_trade_group(t)[0] not in done_groups]
                # Keep best (lowest number) per group
                by_group: dict[str, tuple] = {}
                for t in available:
                    g, imp = self.parse_trade_group(t)
                    if g not in by_group or imp < by_group[g][1]:
                        by_group[g] = (t, imp)
                available = [v[0] for v in by_group.values()]

            if available:
                filtered[uid] = {**data, 'trade_types': available}

        sorted_users = sorted(filtered.items(), key=lambda x: x[1]['oldest_days'])
        print(f"\nGlobal priority list ({len(sorted_users)} users):")
        for i, (uid, d) in enumerate(sorted_users[:10], 1):
            print(f"  {i}. {d['username']} – {d['oldest_days']:.1f} days – {', '.join(d['all_trade_types'])}")

        self._write_users_txt(sorted_users)
        return sorted_users

    def _write_users_txt(self, sorted_users, header="Global user priority list (sorted by oldest owned item - youngest oldest first)"):
        try:
            with open('users.txt', 'w', encoding='utf-8') as f:
                f.write(f"{header}:\n")
                for i, (uid, d) in enumerate(sorted_users[:100], 1):
                    f.write(f"  {i}. {d['username']} – {d['oldest_days']:.1f} days"
                            f" – {', '.join(d.get('all_trade_types', d['trade_types']))}\n")
        except Exception as e:
            print(f"Error saving users.txt: {e}")

    # ---- Trade sending -----------------------------------------------------

    def load_sent_trades(self) -> dict:
        abs_path = os.path.abspath(self.sent_trades_file)
        data = self._load_json_cache(self.sent_trades_file, None)
        if data is None:
            print(f"Sent trades file not found at: {abs_path}")
            print("Starting with empty trade history.")
            return {}
        if not isinstance(data, dict):
            print(f"Warning: {abs_path} had unexpected format. Resetting.")
            return {}
        
        total_trades = sum(len(v) for v in data.values())
        print(f"Loaded {total_trades} sent trades for {len(data)} users from: {abs_path}")
        return data

    def save_sent_trades(self):
        for attempt in range(3):
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self.sent_trades_file)), exist_ok=True)
                with open(self.sent_trades_file, 'w') as f:
                    json.dump(self.sent_trades, f)
                total = sum(len(v) for v in self.sent_trades.values())
                print(f"Saved {total} trades across {len(self.sent_trades)} users.")
                return
            except PermissionError:
                if attempt < 2:
                    time.sleep(0.5)
                else:
                    print("[ERROR] Permission denied saving sent_trades.json")
            except Exception as e:
                if attempt < 2:
                    time.sleep(0.5)
                else:
                    print(f"[ERROR] Could not save sent_trades.json: {e}")
                    traceback.print_exc()

    def _record_trade(self, user_id_str: str, trade_type: str):
        self.sent_trades.setdefault(user_id_str, []).append(trade_type)
        self.save_sent_trades()

    def _parse_trade_errors(self, response: requests.Response):
        """Return a result code from an error response body, or None."""
        try:
            for err in response.json().get('errors', []):
                code, msg = err.get('code'), err.get('message', '').lower()
                if code == 22 and 'privacy' in msg:
                    return 'PRIVACY'
                if code == 24 and 'on hold' in msg:
                    return 'ON_HOLD'
                if code == 14 and 'too many' in msg:
                    return 'TRADE_LIMIT'
        except Exception:
            pass
        return None

    def _post_trade(self, payload: dict, headers: dict) -> requests.Response:
        return self.roblox_session.post(_TRADE_URL, data=json.dumps(payload), headers=headers)

    def _handle_trade_response(self, response: requests.Response, payload: dict,
                               username: str, uid_str: str, trade_type: str):
        """
        Interpret a trade response and return one of:
          True | False | 'TOO_MANY_REQUESTS' | 'TRADE_LIMIT'
        """
        status = response.status_code

        if status == 200:
            data = response.json()
            trade_id = data.get('id') or data.get('tradeId') or '<unknown>'
            print(f"Trade {trade_type} sent to {username} (ID: {trade_id})")
            self._record_trade(uid_str, trade_type)
            return True

        if status == 429:
            print(f"Rate limited for {username}. Waiting 15s...")
            time.sleep(15)
            return 'TOO_MANY_REQUESTS'

        if status in (401, 403):
            result = self.handle_2fa_challenge(response, payload, username)
            if result is True:
                self._record_trade(uid_str, trade_type)
            return result

        # Other error — parse body
        parsed = self._parse_trade_errors(response)
        if parsed == 'PRIVACY':
            print(f"Skipping {username}: privacy settings too strict.")
            self._record_trade(uid_str, trade_type)
            return False
        if parsed == 'ON_HOLD':
            print(f"Trade failed for {username}: items are on hold.")
            return False
        if parsed == 'TRADE_LIMIT':
            print(f"Trade limit hit for {username}.")
            return 'TRADE_LIMIT'
        # Unrecognised error — always log so failures are visible
        try:
            body = response.text[:300]
        except Exception:
            body = '<unreadable>'
        print(f"Trade {trade_type} failed for {username}: HTTP {status} — {body}")
        return False

    def send_trade(self, target_user_id, target_username: str,
                   target_uaids: list, trade_type: str):
        uid_str = str(target_user_id)

        # Already-sent guard
        sent = self.sent_trades.get(uid_str, [])
        if '*' in sent or trade_type in sent:
            print(f"Already sent {trade_type} to {target_username}")
            return False
        if self.only_one_trade_per_tradegroup:
            group, _ = self.parse_trade_group(trade_type)
            if any(self.parse_trade_group(t)[0] == group for t in sent):
                print(f"Already sent a {group} trade to {target_username}")
                return False

        # Look up config
        info = next((t for t in self.trade_types if t['type'] == trade_type), None)
        if not info:
            print(f"Trade type {trade_type} not found")
            return False

        cfg         = self.trade_configs[info['config_name']]
        offer_robux = cfg.get('offering_robux', 0)
        req_robux   = cfg.get('required_robux', 0)

        # ----- Fetch target user's Cloud V2 inventory for CCID conversion + value -----
        target_inv = self._fetch_cloud_v2_inventory(target_user_id)

        # Calculate target user's total value using Rolimons RAP data
        target_total_value = sum(
            self.valid_limited_asset_ids.get(item['asset_id'], 0)
            for item in target_inv
        )

        # MAX_USER_VALUE filter — skip users who are too rich
        if self.max_user_value_enabled and target_total_value > self.max_user_value:
            print(f"  Skipping {target_username}: value {target_total_value:,} > max {self.max_user_value:,}")
            return 'VALUE_TOO_HIGH'

        # Build UAID→CCID lookup from target's inventory
        target_uaid_to_ccid = {}
        for item in target_inv:
            if item['uaid'] and item['ccid']:
                target_uaid_to_ccid[str(item['uaid'])] = item['ccid']

        # Convert target UAIDs to CCIDs
        target_ccids = []
        for uaid in target_uaids:
            ccid = target_uaid_to_ccid.get(str(uaid))
            if not ccid:
                print(f"  Could not find CCID for target UAID {uaid} — skipping trade")
                return False
            target_ccids.append(ccid)

        # Gather our CCIDs
        offer_ccids = []
        for aid, item_info in cfg['offering_items'].items():
            qty    = item_info.get('qty', 1)
            picked = self._pick_ccids(aid, qty)
            if picked is None:
                name = item_info.get('name', self._item_name(aid))
                print(f"Insufficient available CCIDs for {name} (need {qty})")
                return False
            offer_ccids.extend(picked)

        if not offer_ccids:
            print("No CCIDs assembled for offer.")
            return False

        payload = {
            "senderOffer": {
                "userId": self.your_user_id,
                "robux": offer_robux,
                "collectibleItemInstanceIds": offer_ccids
            },
            "recipientOffer": {
                "userId": target_user_id,
                "robux": req_robux,
                "collectibleItemInstanceIds": target_ccids
            }
        }
        headers = {
            'Content-Type':  'application/json',
            'Accept':        'application/json',
            'X-CSRF-TOKEN':  self.x_csrf_token,
        }

        try:
            response = self._post_trade(payload, headers)
            return self._handle_trade_response(response, payload, target_username, uid_str, trade_type)
        except Exception as e:
            print(f"Trade {trade_type} exception for {target_username}: {e}")
            traceback.print_exc()
            return False

    # ---- 2FA ---------------------------------------------------------------

    def handle_2fa_challenge(self, original_response: requests.Response,
                              payload: dict, target_username: str):
        if not self.opt_secret:
            print("2FA challenge encountered but no OPT secret provided.")
            return False
        if original_response.headers.get('rblx-challenge-type') != 'twostepverification':
            return False

        challenge_id = original_response.headers.get('rblx-challenge-id')
        if not challenge_id:
            return False

        try:
            meta              = json.loads(base64.b64decode(
                                    original_response.headers.get('rblx-challenge-metadata', '')))
            meta_challenge_id = meta.get('challengeId', challenge_id)
            action_type       = meta.get('actionType', 'Generic')
        except Exception:
            meta_challenge_id = challenge_id
            action_type       = 'Generic'

        # If IDs mismatch, get a fresh challenge
        if meta_challenge_id != challenge_id:
            print(f"2FA challenge ID mismatch for {target_username}, refreshing...")
            self.x_csrf_token = self.get_csrf_token()
            if not self.x_csrf_token:
                return False
            r2 = self._post_trade(payload, {
                'Content-Type': 'application/json', 'Accept': 'application/json',
                'X-CSRF-TOKEN': self.x_csrf_token,
            })
            if r2.status_code != 403 or 'rblx-challenge-id' not in r2.headers:
                return False
            challenge_id      = r2.headers['rblx-challenge-id']
            try:
                meta              = json.loads(base64.b64decode(r2.headers.get('rblx-challenge-metadata', '')))
                meta_challenge_id = meta.get('challengeId', challenge_id)
                action_type       = meta.get('actionType', 'Generic')
            except Exception:
                meta_challenge_id = challenge_id

        session = requests.Session()
        session.cookies['.ROBLOSECURITY'] = self.roblox_cookie
        self.x_csrf_token = self.get_csrf_token()
        if not self.x_csrf_token:
            return False
        hdrs = {'Content-Type': 'application/json', 'Accept': 'application/json',
                'X-CSRF-TOKEN': self.x_csrf_token}

        # Step 1: TWOSTEP verify
        start = time.time()
        otp   = pyotp.TOTP(self.opt_secret).now()
        print(f"2FA for {target_username}: TOTP = {otp}")
        ts_url = (f"https://twostepverification.roblox.com/v1/users/{self.your_user_id}"
                  f"/challenges/authenticator/verify")
        ts_r = session.post(ts_url, json={'challengeId': meta_challenge_id,
                                           'actionType': action_type, 'code': otp}, headers=hdrs)

        if ts_r.status_code != 200:
            if ts_r.status_code == 400 and "Invalid challenge ID" in ts_r.text:
                wait = max(0, min(5, 30 - (time.time() - start)))
                time.sleep(wait)
                otp  = pyotp.TOTP(self.opt_secret).now()
                self.x_csrf_token = self.get_csrf_token()
                hdrs['X-CSRF-TOKEN'] = self.x_csrf_token
                ts_r = session.post(ts_url, json={'challengeId': meta_challenge_id,
                                                   'actionType': action_type, 'code': otp}, headers=hdrs)
            if ts_r.status_code != 200:
                print(f"2FA TWOSTEP failed for {target_username}: {ts_r.status_code} - {ts_r.text}")
                return False

        verification_token = ts_r.json().get('verificationToken')
        if not verification_token:
            print(f"2FA: no verification token for {target_username}")
            return False

        # Step 2: CONTINUE
        challenge_meta = {'verificationToken': verification_token, 'rememberDevice': False,
                          'challengeId': meta_challenge_id, 'actionType': action_type}
        meta_json   = json.dumps(challenge_meta, separators=(',', ':'))
        meta_b64    = base64.b64encode(meta_json.encode()).decode()
        cont_r = session.post('https://apis.roblox.com/challenge/v1/continue',
                              json={'challengeId': challenge_id,
                                    'challengeMetadata': meta_json,
                                    'challengeType': 'twostepverification'},
                              headers=hdrs)
        if cont_r.status_code != 200:
            print(f"2FA CONTINUE failed for {target_username}: {cont_r.status_code}")
            return False

        # Step 3: Resend trade with 2FA headers
        trade_hdrs = {**hdrs,
                      'rblx-challenge-type':     'twostepverification',
                      'rblx-challenge-id':        challenge_id,
                      'rblx-challenge-metadata':  meta_b64}
        trade_r = session.post(_TRADE_URL, data=json.dumps(payload), headers=trade_hdrs)

        if trade_r.status_code == 200:
            print(f"Trade sent after 2FA to {target_username}: ID {trade_r.json().get('id')}")
            return True
        if trade_r.status_code == 429:
            time.sleep(15)
            return 'TOO_MANY_REQUESTS'
        parsed = self._parse_trade_errors(trade_r)
        if parsed == 'TRADE_LIMIT':
            return 'TRADE_LIMIT'
        print(f"2FA TRADE failed for {target_username}: {trade_r.status_code} - {trade_r.text}")
        return False

    def apply_sharking_filter(self, global_user_priority, _all_candidates):
        print(f"\n{'='*60}\nSHARKING MODE ACTIVE\n"
              f"  Max trade ads:  {self.sharking_max_trade_ads}\n"
              f"  Candidates:     {len(global_user_priority)}\n{'='*60}")

        passed, err, ad_fail = [], 0, 0
        for i, (uid, data) in enumerate(global_user_priority, 1):
            if i % 10 == 0:
                print(f"  Progress: {i}/{len(global_user_priority)}, passed: {len(passed)}")
            ads = self.fetch_player_trade_ad_count(uid)
            if ads is None:
                err += 1; continue
            if ads >= self.sharking_max_trade_ads:
                ad_fail += 1; continue
            print(f"  ✓ {data['username']} (ads: {ads})")
            passed.append((uid, data))
            if len(passed) >= 100:
                break

        print(f"\nSharking: {len(passed)} passed, {ad_fail} ad-filtered, {err} errors")
        self.send_discord_webhook(
            f"🦈 **Sharking Complete**\n"
            f"Passed: {len(passed)} | Ad fail: {ad_fail} | Errors: {err}")
        return passed

    # ---- Cache cleanup -----------------------------------------------------

    def _cleanup_old_cache_files(self):
        now = time.time()
        deleted = 0
        for f in glob.glob("caches/item caches/owners_cache_*.json"):
            try:
                if now - os.path.getmtime(f) > _CACHE_TTL:
                    os.remove(f)
                    deleted += 1
            except OSError:
                pass
        print(f"Cache cleanup: removed {deleted} expired file(s)." if deleted
              else "Cache cleanup: nothing to remove.")

    # ---- Main run loop -----------------------------------------------------

    def run(self, max_trades_sent=None):
        print("Starting trading bot...")
        self.send_discord_webhook("🚀 **Trade Bot Started**")

        groups = {self.parse_trade_group(t['type'])[0] for t in self.trade_types}
        print(f"Trade groups ({len(groups)}): {', '.join(sorted(groups))}")

        total_prev = sum(len(v) for v in self.sent_trades.values())
        print(f"Previously sent: {total_prev} trades across {len(self.sent_trades)} users")
        if max_trades_sent:
            print(f"Max trades this run: {max_trades_sent}")

        total_sent = 0
        consecutive_rate_limit = 0
        consecutive_trade_limit = 0
        users_sent_to = []  # Track users we actually sent trades to

        try:
            all_candidates       = self.find_candidates()
            global_user_priority = self.get_global_user_priority(all_candidates)
            self.send_discord_webhook(
                f"✅ **Candidates Found:** {len(global_user_priority)} users to process.")

            if self.sharking_mode:
                global_user_priority = self.apply_sharking_filter(global_user_priority, all_candidates)
                self._write_users_txt(global_user_priority,
                                      header="Sharking mode filtered users")

            if self.start_time_delay > 0:
                elapsed = (time.time() - self.script_start_time) / 60
                wait    = max(0, self.start_time_delay - elapsed)
                if wait > 0:
                    print(f"Waiting {wait:.1f} min before sending trades...")
                    time.sleep(wait * 60)

            for i, (uid, data) in enumerate(global_user_priority, 1):
                try:
                    username      = data['username']
                    trade_types   = data['trade_types']
                    uid_str       = str(uid)
                    print(f"\nUser {i}/{len(global_user_priority)}: {username}"
                          f" ({data['oldest_days']:.1f} days)")

                    sent_groups_this_user: set[str] = set()
                    user_skipped_value = False

                    for tt_name in trade_types:
                        if self.only_one_trade_per_tradegroup:
                            g, _ = self.parse_trade_group(tt_name)
                            if g in sent_groups_this_user:
                                continue

                        if uid not in all_candidates.get(tt_name, {}).get('candidates', {}):
                            continue
                        cinfo = all_candidates[tt_name]['candidates'][uid]
                        desc  = all_candidates[tt_name]['trade_type']['description']
                        print(f"  → {tt_name}: {desc}")

                        result = self.send_trade(uid, username, cinfo['uaids'], tt_name)

                        # If user's value is too high, skip all remaining trades for them
                        if result == 'VALUE_TOO_HIGH':
                            user_skipped_value = True
                            break

                        # Retry loop for rate limiting
                        retries = 0
                        while result == 'TOO_MANY_REQUESTS' and retries < 10:
                            retries += 1
                            consecutive_rate_limit += 1
                            wait = 15 + (retries - 1) * 5
                            print(f"  Rate limited (retry {retries}/10). Waiting {wait}s...")
                            time.sleep(wait)
                            result = self.send_trade(uid, username, cinfo['uaids'], tt_name)

                        if result is True:
                            total_sent += 1
                            consecutive_rate_limit  = 0
                            consecutive_trade_limit = 0
                            users_sent_to.append((uid, data))
                            if self.only_one_trade_per_tradegroup:
                                sent_groups_this_user.add(self.parse_trade_group(tt_name)[0])
                            if max_trades_sent and total_sent >= max_trades_sent:
                                print(f"\nReached max trade limit ({max_trades_sent}). Stopping.")
                                self.send_discord_webhook(
                                    f"🛑 **Cap Reached** – sent {total_sent} trades.")
                                self._write_users_txt(users_sent_to,
                                                      header="Users actually sent trades to this run")
                                return
                        elif result == 'TRADE_LIMIT':
                            consecutive_trade_limit += 1
                            if consecutive_trade_limit >= 2:
                                print("Trade limit hit twice. Stopping.")
                                self.send_discord_webhook(
                                    f"⚠️ **Trade Limit** – stopping. Sent: {total_sent}")
                                self._write_users_txt(users_sent_to,
                                                      header="Users actually sent trades to this run")
                                return

                        time.sleep(self.delay_between_trade_types)

                    if i < len(global_user_priority):
                        time.sleep(self.delay_between_users)

                except Exception as e:
                    print(f"Error processing user {uid}: {e}")
                    traceback.print_exc()

            print("\nFinished processing all users.")
            self._cleanup_old_cache_files()
            self._write_users_txt(users_sent_to,
                                  header="Users actually sent trades to this run")
            self.send_discord_webhook(
                f"🏁 **Run Finished** – {len(global_user_priority)} users, {total_sent} trades sent.")

        except KeyboardInterrupt:
            print("\nBot stopped by user.")
            self._write_users_txt(users_sent_to,
                                  header="Users actually sent trades to this run")
            self.send_discord_webhook("🛑 **Bot Stopped** – user interrupted.")
        except Exception as e:
            print(f"Critical error: {e}")
            self.send_discord_webhook(f"🚨 **Error**\n```{e}```")
            traceback.print_exc()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    ROBLOX_COOKIE = ""
    OPT_SECRET    = ""

    # =========================================================================
    # CONFIGURATION
    # =========================================================================
    GOOGLE_SHEETS_SHEET_ID          = ""
    GOOGLE_SHEETS_SHEET_GID         = None      # Set to int GID to target a specific tab

    ONLY_ONE_TRADE_PER_TRADEGROUP   = True
    MAX_TRADES_SENT                 = 85        # None for unlimited
    START_TIME_DELAY_MINUTES        = 0

    OWNED_SINCE_MIN_DAYS            = 2
    OWNED_SINCE_MAX_DAYS            = 90
    LAST_ONLINE_MAX_DAYS            = 14

    DELAY_BETWEEN_TRADE_TYPES_SECONDS = 1
    DELAY_BETWEEN_USERS_SECONDS       = 5

    DISCORD_WEBHOOK_URL             = ""

    SHARKING_MODE                   = False
    SHARKING_MAX_TRADE_ADS          = 100

    MAX_USER_VALUE_ENABLED          = False        # Toggle max user value filter
    MAX_USER_VALUE                  = 100_000     # Skip users with RAP above this

    ROBLOX_CLOUD_API_KEY            = ""

    ROLIMONS_ROLI_DATA              = "REDACTED_CREDENTIAL"
    ROLIMONS_ROLI_VERIFICATION      = "REDACTED_CREDENTIAL"
    # =========================================================================

    TRADE_CONFIGS = {}
    if GOOGLE_SHEETS_SHEET_ID:
        TRADE_CONFIGS = load_trade_configs_from_google_sheets(
            GOOGLE_SHEETS_SHEET_ID, GOOGLE_SHEETS_SHEET_GID)
        if TRADE_CONFIGS:
            print(f"Loaded {len(TRADE_CONFIGS)} trade configurations from Google Sheets")
        else:
            print("Warning: no trade configurations loaded from Google Sheets.")
    else:
        print("Error: GOOGLE_SHEETS_SHEET_ID is required.")

    if not TRADE_CONFIGS:
        print("Error: no trade configurations available. Exiting.")
    else:
        bot = RobloxTradingBot(
            ROBLOX_COOKIE, OPT_SECRET, TRADE_CONFIGS,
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
            max_user_value_enabled=MAX_USER_VALUE_ENABLED,
            max_user_value=MAX_USER_VALUE,
            cloud_api_key=ROBLOX_CLOUD_API_KEY,
            rolimons_roli_data=ROLIMONS_ROLI_DATA,
            rolimons_roli_verification=ROLIMONS_ROLI_VERIFICATION,
        )
        if bot.your_user_id and bot.user_ccids and bot.x_csrf_token:
            bot.run(max_trades_sent=MAX_TRADES_SENT)
        else:
            print("Setup incomplete. Check cookie/CSRF token.")

    input("\nPress Enter to exit...")