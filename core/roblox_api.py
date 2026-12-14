r'''Roblox/Rolimons HTTP layer for the Unified App.

Ported at STRICT behavioral parity from Trade Bot/Main.py (commit 9a6db51):
same URLs, payloads, retries, sleeps, error-code handling, and 2FA flow.
State concerns (sent-trades history, trade configs, CCID picking, groups)
stay in the executor; this module takes callbacks instead.

# WARNING: Using this script may violate Roblox's Terms of Service. Use at your own risk.
# This script automates trading, which is against Roblox ToS. It also uses unofficial APIs and scraping.
# You are responsible for any account actions or bans.
'''

import base64
import hashlib
import json
import re
import time

import pyotp
import requests
from core import rate_limits as rate


TRADE_SEND_URL = 'https://trades.roblox.com/v2/trades/send'
ROLIMONS_ITEMDETAILS_URL = 'https://api.rolimons.com/items/v3/itemdetails'
CATALOG_DETAILS_URL = 'https://catalog.roblox.com/v1/catalog/items/details'

# Every auth/inventory/catalog/trade POST gets this: a hung socket with no
# timeout used to make Stop a no-op (daemon thread, stop only sets an event)
# and fed ambiguous mid-flight failures into the re-send paths below.
REQUEST_TIMEOUT = 30


class RequestStopped(RuntimeError):
    pass


class RequestBlocked(RuntimeError):
    pass


class RobloxClient:
    '''Owns both sessions, CSRF, identity, and all read-side HTTP calls.'''

    def __init__(self, roblox_cookie, opt_secret=None, cloud_api_key='',
                 rolimons_roli_data='', rolimons_roli_verification=''):
        self.log_fn = print  # injected by webui to dual-write logbox+console
        self.stop_check = None  # callable -> True when a stop was requested; cuts _stoppable_sleep short
        self.roblox_session = requests.Session()
        self.roblox_cookie = roblox_cookie
        self.roblox_session.cookies['.ROBLOSECURITY'] = roblox_cookie

        self.opt_secret = opt_secret
        self.cloud_api_key = cloud_api_key

        # Rolimons session with browser headers and cookies (parity with Main.py __init__)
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

        self.rolimons_item_values = None  # merged assets+bundles from v3 itemdetails
        self.bundle_ids = set()  # ids that live under 'bundles' in the v3 payload (the flat merge loses this)
        # A fresh install has no authenticated session to initialize.
        self.x_csrf_token = self.get_csrf_token() if roblox_cookie else None
        # 2a: executor hook - called with [ccid, ...] + parsed reason when a
        # trade fails because of on-hold/invalid instances (ours to park).
        self.park_cb = None

    # ------------------------------------------------------------------ auth

    def _log(self, msg):
        fn = getattr(self, 'log_fn', print)
        fn(msg)

    def _rate_wait(self, scope, stop_check=None):
        stopped = stop_check or getattr(self, "stop_check", None) or (lambda: False)
        return rate.wait_ready(scope, stop_check=stopped, sleep=self._stoppable_sleep)

    def _read_request(self, request, scope, profile="retry_after_only",
                      attempts=3, base=2, stop_check=None, log_fn=None):
        """Retry only an explicitly read-only operation, never a trade POST."""
        log = log_fn or (lambda message: self._log("[rate] " + message))
        for attempt in range(attempts):
            if not self._rate_wait(scope, stop_check):
                raise RequestStopped("request stopped")
            try:
                response = request()
            except (requests.RequestException, OSError, TimeoutError):
                if attempt == attempts - 1:
                    raise
                rate.defer(scope, rate.backoff(base, attempt))
                log(f"attempt {attempt + 1}/{attempts}: transport failure, "
                    f"wait {rate.remaining(scope):.1f}s")
                continue
            headers = rate.headers_of(getattr(response, "headers", {}))
            if headers.get("cf-mitigated", "").lower() == "challenge":
                raise RequestBlocked("request blocked by challenge")
            delay, basis = rate.rate_delay(profile, response.status_code, headers,
                                           fallback_delay=rate.backoff(base, attempt))
            if delay is not None:
                rate.defer(scope, max(0.25, delay) if response.status_code == 429 else delay)
            if response.status_code not in (429, 500, 502, 503, 504):
                return response
            if delay is None:
                rate.defer(scope, rate.backoff(base, attempt))
            log(f"attempt {attempt + 1}/{attempts}: {profile} HTTP {response.status_code}, "
                f"wait {rate.remaining(scope):.1f}s ({basis or 'backoff'})")
            if attempt == attempts - 1:
                return response

    def _trade_rate_scope(self):
        identity = hashlib.sha256(str(getattr(self, "roblox_cookie", "")).encode()).hexdigest()
        return ("roblox_trade", identity)

    def get_csrf_token(self):
        try:
            response = self.roblox_session.post('https://auth.roblox.com/v2/logout',
                                               timeout=REQUEST_TIMEOUT)
            if response.status_code == 403:
                return response.headers.get('x-csrf-token')
            elif response.status_code == 401:
                self._log("Invalid Roblox cookie (.ROBLOSECURITY) or session expired.")
        except Exception as e:
            self._log(f"Error fetching CSRF token: {e}")
        return None

    def _refresh_csrf_token(self):
        """Refresh CSRF without ever clobbering a working token with None.

        A failed refresh (429/5xx/network) returns None from get_csrf_token;
        assigning that drops the X-CSRF-TOKEN header outright and every later
        send 403s. Keep the old token and let the next 403 trigger a retry.
        Returns the usable token (possibly the pre-existing one) or None."""
        token = self.get_csrf_token()
        if token:
            self.x_csrf_token = token
        else:
            self._log("CSRF refresh failed; keeping existing token")
        return self.x_csrf_token

    def get_user_id(self):
        cached = getattr(self, '_cached_user_id', None)
        if cached:
            return cached
        try:
            response = self.roblox_session.get('https://users.roblox.com/v1/users/authenticated',
                                                     timeout=REQUEST_TIMEOUT)
            if response.status_code == 200:
                uid = response.json().get('id')
                self._cached_user_id = uid
                return uid
            elif response.status_code in [401, 403]:
                self._log("Invalid Roblox cookie (.ROBLOSECURITY) or session expired.")
            else:
                self._log(f"Failed to authenticate user (status {response.status_code})")
        except Exception as e:
            self._log(f"Error fetching user ID: {e}")
        return None

    def validate_opt_secret(self):
        if not re.match(r'^[A-Z2-7]+=*$', self.opt_secret):
            self._log("OPT_SECRET invalid: Not a valid base32 string.")
            return
        try:
            totp = pyotp.TOTP(self.opt_secret).now()
            self._log(f"OPT_SECRET valid: Generated 6-digit TOTP code ({totp}).")
        except Exception as e:
            self._log(f"OPT_SECRET invalid: Failed to generate TOTP code: {e}")

    # --------------------------------------------------------------- discord

    # ------------------------------------------------------- rolimons reads

    def fetch_rolimons_item_details(self):
        '''Fetch all item details from Rolimons API (v3). Returns the merged
        {asset_id: [name, acronym, rap, value, ...]} dict, or {} on failure.
        The first successful fetch is cached for the whole session (gate +
        combo share one request); refresh by restarting or re-entering
        credentials (which rebuilds the client).'''
        now = time.time()
        cached = getattr(self, "_details_cache", None)
        if cached:
            return cached[1]
        self._log("Fetching item details from Rolimons...")
        try:
            response = self._read_request(
                lambda: self.rolimons_session.get(ROLIMONS_ITEMDETAILS_URL, timeout=15),
                ("rolimons_catalog",), base=10)
            if response.status_code == 200:
                data = response.json()
                if data.get('success'):
                    assets = data.get('assets', {})
                    bundles = data.get('bundles', {})
                    self.bundle_ids = set(bundles.keys())
                    self.rolimons_item_values = {**assets, **bundles}
                    self._details_cache = (now, self.rolimons_item_values)
                    self._details_fetch_error = ""
                    self._log(f"[rolimons] fetched {len(self.rolimons_item_values)} item details from Rolimons")
                    return self.rolimons_item_values
                else:
                    self._details_fetch_error = "Rolimons API returned success=False"
                    self._log(f"[api] Rolimons API returned success=False")
            elif response.status_code == 429:
                    self._details_fetch_error = f"Rolimons rate limited (HTTP 429)"
                    self._log("[api] Rolimons item details rate limited; data unavailable until cooldown.")
            else:
                self._details_fetch_error = f"Rolimons fetch failed: HTTP {response.status_code}"
                self._log(f"[api] Failed to fetch Rolimons item details: HTTP {response.status_code}")
        except Exception as e:
            self._details_fetch_error = f"Rolimons fetch error: {e}"
            self._log(f"[api] Error fetching Rolimons item details: {e}")
        return {}

    def get_rolimons_fetch_error(self):
        '''Last failure reason for the details fetch, for honest 502 messages.'''
        return getattr(self, "_details_fetch_error", "")

    _BROWSER_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                   '(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36')

    def _thumbnail_get(self, url):
        '''GET a thumbnails.roblox.com batch with a browser UA (Roblox 403s the
        default python-requests UA). One retry on 403/429. Returns the response
        or None, logging the body snippet on final failure.'''
        headers = {'accept': 'application/json', 'User-Agent': self._BROWSER_UA}
        try:
            response = self._read_request(
                lambda: self.roblox_session.get(url, headers=headers, timeout=15),
                ("roblox_thumbnails",), attempts=2)
            if response.status_code == 200:
                return response
            self._log(f"[api] thumbnail batch failed: HTTP {response.status_code}")
        except Exception:
            self._log("[api] thumbnail fetch unavailable or stopped")
        return None

    def _stoppable_sleep(self, seconds):
        '''Sleep in 0.5s slices so a stop request cuts waits short.'''
        end = time.time() + seconds
        while True:
            remaining = end - time.time()
            if remaining <= 0:
                return
            if getattr(self, "stop_check", None) and self.stop_check():
                return
            time.sleep(min(0.5, remaining))

    def _classify_429(self, response, target_username, context):
        '''Parse a 429 body: Roblox code 14 (trade cap) must NOT sleep+retry.
        Returns 'TRADE_LIMIT' or 'TOO_MANY_REQUESTS' (with a stoppable wait).'''
        try:
            body = response.json()
            errors = body.get("errors") if isinstance(body, dict) else None
            for error in errors or []:
                if error.get('code') == 14:
                    self._log(f"Roblox trade limit reached for {target_username} ({context}).")
                    return 'TRADE_LIMIT'
        except Exception:
            errors = None
        h = rate.headers_of(getattr(response, "headers", {}))
        if (h.get("cf-mitigated") == "challenge" or not isinstance(errors, list)
                or not errors or not all(isinstance(e, dict) and "code" in e for e in errors)):
            self._log("Unrecognized trade rejection; no automatic resend.")
            return False
        delay, _ = rate.rate_delay("retry_after_only", 429, h, fallback_delay=15)
        rate.defer(self._trade_rate_scope(), max(0.25, delay))
        self._log(f"Trade request rate limited ({context}); cooldown recorded.")
        return 'TOO_MANY_REQUESTS'

    def fetch_thumbnails(self, asset_ids, bundle_ids=None):
        '''Batch-fetch card thumbnails (server-side; the API sends no CORS
        headers so this must never move into the browser). Batches of 50,
        420x420 Png - same recipe CCID Copier used. Ids in bundle_ids go to
        the dedicated /v1/bundles/thumbnails route (the /assets endpoint
        returns nothing for bundles). Returns {str(asset_id): image_url};
        missing/failed ids are simply absent.'''
        urls = {}
        bundles = {str(b) for b in bundle_ids or ()}
        ids = [a for a in asset_ids if a]
        assets = [a for a in ids if str(a) not in bundles]
        bundles_missing = [a for a in ids if str(a) in bundles]
        for i in range(0, len(assets), 50):
            batch = assets[i:i + 50]
            q = ','.join(str(a) for a in batch)
            response = self._thumbnail_get(
                f'https://thumbnails.roblox.com/v1/assets?assetIds={q}'
                f'&size=420x420&format=Png&isCircular=false')
            if response is None:
                continue
            try:
                for entry in response.json().get('data', []):
                    if entry.get('state') == 'Completed' and entry.get('imageUrl'):
                        urls[str(entry['targetId'])] = entry['imageUrl']
            except Exception as e:
                self._log(f"[api] error parsing thumbnail batch: {e}")
        for i in range(0, len(bundles_missing), 50):
            batch = bundles_missing[i:i + 50]
            q = '&'.join(f'bundleIds={b}' for b in batch)
            response = self._thumbnail_get(
                f'https://thumbnails.roblox.com/v1/bundles/thumbnails?{q}'
                f'&size=420x420&format=Png')
            if response is None:
                continue
            try:
                for entry in response.json().get('data', []):
                    if entry.get('state') == 'Completed' and entry.get('imageUrl'):
                        urls[str(entry['targetId'])] = entry['imageUrl']
            except Exception as e:
                self._log(f"[api] error parsing bundle thumbnail batch: {e}")
        return urls

    def fetch_user_thumbnails(self, user_ids):
        '''Batch-fetch avatar headshots (server-side; this API also sends no
        CORS headers so it must never move into the browser). Chunks of 100
        ids with a small pause between batches, 150x150 Png. Returns
        {str(user_id): image_url}; missing/failed ids are simply absent.'''
        urls = {}
        ids = [u for u in user_ids if u]
        for i in range(0, len(ids), 100):
            batch = ids[i:i + 100]
            q = ','.join(str(u) for u in batch)
            response = self._thumbnail_get(
                f'https://thumbnails.roblox.com/v1/users/avatar-headshot'
                f'?userIds={q}&size=150x150&format=Png&isCircular=false')
            if response is not None:
                try:
                    for entry in response.json().get('data', []):
                        if entry.get('state') == 'Completed' and entry.get('imageUrl'):
                            urls[str(entry['targetId'])] = entry['imageUrl']
                except Exception as e:
                    self._log(f"[api] error parsing avatar batch: {e}")
            if i + 100 < len(ids):
                time.sleep(0.3)
        return urls

    def fetch_bc_copies_data(self, item_id, log_fn=None, should_abort=None, *,
                             is_bundle=False):
        '''Fetch and parse bc_copies_data directly from a Rolimons item page.

        Every failed attempt is reported through log_fn (defaults to print) so
        a hanging fetch is visible instead of silent; should_abort (callable)
        cancels the retry ladder within ~0s between attempts.'''
        log_fn = log_fn or self._log
        item_url = f"https://www.rolimons.com/{'bundle' if is_bundle else 'item'}/{item_id}"
        try:
            response = self._read_request(
                lambda: self.rolimons_session.get(item_url, timeout=20),
                ("rolimons_web",), "rolimons_web", attempts=20, base=10,
                stop_check=should_abort,
                log_fn=lambda message: log_fn(f"[owners] item {item_id}: {message}"))
        except RequestStopped:
            raise RuntimeError("owner fetch aborted by stop request") from None
        if response.status_code != 200:
            values = getattr(self, "rolimons_item_values", {}) or {}
            if values and str(item_id) in values:
                why = f"Rolimons tracks item {item_id} but its page returned HTTP {response.status_code}"
            elif values and response.status_code == 404:
                why = ("item is NOT a Rolimons-tracked catalog item - it looks like "
                       "a UAID (instance id); fix/remove this row in your trades")
            else:
                why = f"owner page HTTP {response.status_code}"
            log_fn(f"[owners] {why}")
            raise RuntimeError(why)
        data = self._parse_bc_copies_data_from_html(response.text or "")
        count = data.get("num_bc_copies") if isinstance(data, dict) else None
        if not (isinstance(count, int) and not isinstance(count, bool) and count >= 0
                and all(isinstance(data.get(key), list) and len(data[key]) >= count
                        for key in ("owner_ids", "bc_uaids"))):
            raise RuntimeError("owner page parse failed: bc_copies_data missing or malformed")
        return data

    @staticmethod
    def _parse_bc_copies_data_from_html(html):
        '''Extract and parse bc_copies_data JS object from Rolimons item HTML.'''
        match = re.search(r'\b(?:var|let|const)\s+bc_copies_data\s*=\s*(\{.*?\});', html, re.DOTALL)
        if not match:
            return None
        raw_obj = match.group(1)
        try:
            return json.loads(raw_obj)
        except json.JSONDecodeError:
            return None

    @staticmethod
    def _safe_get_indexed(values, idx, default):
        try:
            if idx < len(values):
                return values[idx]
            return default
        except Exception:
            return default

    # ------------------------------------------------------------ roblox reads

    def iter_tradable_items(self, user_id):
        '''Yield raw items from the paginated tradable-items endpoint (parity URL/params).
        Caller builds its own views (executor CCID map, gate instance cards).'''
        cursor = None
        while True:
            url = (f'https://trades.roblox.com/v2/users/{user_id}'
                   f'/tradableItems?sortBy=CreationTime&sortOrder=2&limit=100')
            if cursor:
                url += f'&cursor={cursor}'
            try:
                response = self._read_request(
                    lambda: self.roblox_session.get(url, headers={'accept': 'application/json'},
                                                   timeout=REQUEST_TIMEOUT),
                    ("roblox_tradable_inventory",))
            except Exception as e:
                # a dead socket used to escape with no log line at all (the
                # HTTP branch below only sees real responses) - say what died
                self._log(f"Error fetching tradable inventory: {e}")
                raise RuntimeError(
                    f'tradableItems request failed for user {user_id}: {e}') from e
            if response.status_code != 200:
                self._log(f"Error fetching tradable inventory: {response.status_code}")
                reason = "cookie authorization failed" if response.status_code == 401 else "inventory unavailable"
                raise RuntimeError(
                    f'tradableItems HTTP {response.status_code} for user {user_id} '
                    f'- {reason}')
            data = response.json()
            # v2 nests per-copy records inside items[].instances[] - flatten so
            # every yielded dict IS one tradable instance (parity with Main.py).
            for item in data.get('items', []):
                parent = {
                    key: value for key, value in item.items()
                    if key not in {
                        'instances', 'collectibleItemInstanceId', 'instanceId',
                        'isOnHold', 'serialNumber', 'uaid', 'ccid',
                    }
                }
                for instance in item.get('instances') or []:
                    yield {**parent, **instance}
            cursor = data.get('nextPageCursor')
            if not cursor:
                return

    def fetch_cloud_v2_inventory(self, user_id):
        '''Fetch a user's full collectible inventory via Cloud V2 API (UAID->CCID source).

        Returns None on ANY failure (non-200 page, exception, unfinished
        long-running operation): a partial list is indistinguishable from a
        complete one downstream, and the caller caches the result for the
        whole run - caching a truncated list silently skips every trade to
        that user. ''None'' means unknown; [] means the user owns nothing.'''
        if not self.cloud_api_key:
            self._log("Cloud API key missing; cannot fetch target inventory for CCID conversion.")
            return None

        all_items = []
        page_token = None
        while True:
            url = f'https://apis.roblox.com/cloud/v2/users/{user_id}/inventory-items?maxPageSize=100&filter=onlyCollectibles=true;inventoryItemAssetTypes=*'
            if page_token:
                url += f'&pageToken={page_token}'
            try:
                r = self._read_request(
                    lambda: requests.get(url, headers={'x-api-key': self.cloud_api_key}, timeout=15),
                    ("roblox_cloud_inventory",), "roblox_open_cloud")
                if r.status_code != 200:
                    self._log(f"Cloud V2 inventory error for user {user_id}: {r.status_code} - {r.text[:200]}")
                    return None
                data = r.json()
                if not isinstance(data, dict) or data.get("error") is not None:
                    self._log("Cloud V2 inventory returned an operation error")
                    return None
                if data.get("done") is True:
                    data = data.get("response")
                    if not isinstance(data, dict):
                        return None

                if 'path' in data and not data.get('done', True):
                    operation_path = data['path']
                    max_retries = 10
                    retry_delay = 1
                    for _ in range(max_retries):
                        self._stoppable_sleep(retry_delay)
                        if getattr(self, "stop_check", None) and self.stop_check():
                            return None
                        poll_url = f"https://apis.roblox.com/cloud/{operation_path}"
                        pr = self._read_request(
                            lambda: requests.get(poll_url, headers={'x-api-key': self.cloud_api_key}, timeout=15),
                            ("roblox_cloud_inventory",), "roblox_open_cloud")
                        if pr.status_code == 200:
                            data = pr.json()
                            if not isinstance(data, dict) or data.get("error") is not None:
                                self._log("Cloud V2 inventory operation failed")
                                return None
                            if data.get('done'):
                                data = data.get('response')
                                if not isinstance(data, dict):
                                    return None
                                break
                        else:
                            return None
                        retry_delay *= 2
                    else:
                        self._log("Cloud V2 inventory operation did not complete")
                        return None
                    if 'path' in data and not data.get('done', True):
                        self._log(f"Cloud V2 inventory for user {user_id}: operation never finished")
                        return None

                for item in data.get('inventoryItems', []):
                    asset_details = item.get('assetDetails') or {}
                    asset_id_str = asset_details.get('assetId')
                    uaid = asset_details.get('instanceId')
                    collectible = asset_details.get('collectibleDetails') or {}
                    ccid = collectible.get('instanceId')
                    if not asset_id_str:
                        continue
                    try:
                        asset_id = int(asset_id_str)
                    except (TypeError, ValueError):
                        continue  # one bad row must not truncate the page
                    all_items.append({
                        'asset_id': asset_id,
                        'uaid': str(uaid) if uaid else None,
                        'ccid': str(ccid) if ccid else None,
                    })

                page_token = data.get('nextPageToken')
                if not page_token:
                    break
            except Exception as e:
                self._log(f"Cloud V2 inventory exception for user {user_id}: {e}")
                return None

        return all_items

    def fetch_own_collectibles(self, user_id):
        '''Collectibles with per-copy received time ("updated") + isOnHold,
        paginated. Used by the Auto startup delay to predict when held copies
        clear (received + 48h). Returns None on failure (unknown) - partial
        pages must never masquerade as a complete inventory, or the hold
        predictor sees zero held copies and skips the wait.'''
        out = []
        cursor = None
        while True:
            url = (f'https://inventory.roblox.com/v1/users/{user_id}'
                   f'/assets/collectibles?limit=100')
            if cursor:
                url += f'&cursor={cursor}'
            try:
                response = self._read_request(
                    lambda: self.roblox_session.get(url, headers={'accept': 'application/json'},
                                                   timeout=REQUEST_TIMEOUT),
                    ("roblox_collectibles",))
            except Exception as e:
                self._log(f"[hold-wait] collectibles fetch error: {e}")
                return None
            if response.status_code != 200:
                self._log(f"[hold-wait] collectibles fetch failed: HTTP {response.status_code}")
                return None
            if response.status_code != 200:
                self._log(f"[hold-wait] collectibles fetch failed: HTTP {response.status_code}")
                return None
            try:
                data = response.json()
            except Exception as e:
                self._log(f"[hold-wait] collectibles fetch error: {e}")
                return None
            out.extend(data.get('data', []))
            cursor = data.get('nextPageCursor')
            if not cursor:
                return out

    def resolve_item_names(self, asset_ids, item_names_cache):
        '''Resolve names for asset ids using the parity chain:
        local cache -> Rolimons v3 index 0 -> catalog batch POST (100/batch, 3 retries).
        Mutates and returns item_names_cache ({str(id): name}).'''
        all_asset_ids = set(asset_ids)
        if not all_asset_ids:
            self._log("No asset IDs found to resolve")
            return item_names_cache

        ids_to_fetch = []
        cached_count = 0
        rolimons_found = 0

        for asset_id in all_asset_ids:
            asset_id_str = str(asset_id)
            if asset_id_str in item_names_cache:
                cached_count += 1
            elif self.rolimons_item_values and asset_id_str in self.rolimons_item_values:
                roli_name = self.rolimons_item_values[asset_id_str][0].strip()
                item_names_cache[asset_id_str] = roli_name
                rolimons_found += 1
            else:
                ids_to_fetch.append(asset_id)

        self._log(f"Found {len(all_asset_ids)} unique asset IDs:")
        self._log(f"  - {cached_count} from local cache")
        if self.rolimons_item_values:
            self._log(f"  - {rolimons_found} from Rolimons API")
        self._log(f"  - {len(ids_to_fetch)} remaining to fetch from Roblox")

        if not ids_to_fetch:
            self._log("All item names resolved without Roblox API.")
            if rolimons_found > 0:
                pass  # caller persists cache
            return item_names_cache

        batch_size = 100  # Safe limit for catalog API
        successful_fetches = 0
        failed_fetches = 0

        if not getattr(self, 'x_csrf_token', None):
            self.x_csrf_token = self.get_csrf_token()

        headers = {
            'x-csrf-token': self.x_csrf_token,
            'Content-Type': 'application/json'
        }

        for i in range(0, len(ids_to_fetch), batch_size):
            batch = ids_to_fetch[i: i + batch_size]
            payload = {
                "items": [{"itemType": "Asset", "id": int(aid)} for aid in batch]
            }

            max_retries = 3
            batch_success = False

            for attempt in range(max_retries):
                try:
                    if i > 0 and attempt == 0:
                        time.sleep(1)  # Small delay between batches

                    response = self._read_request(
                        lambda: self.roblox_session.post(CATALOG_DETAILS_URL, json=payload,
                            headers=headers, timeout=REQUEST_TIMEOUT),
                        ("roblox_catalog_names",), attempts=1, base=5)

                    if response.status_code == 200:
                        data = response.json()
                        fetched_items = data.get('data', [])
                        for item_data in fetched_items:
                            r_id = item_data.get('id')
                            raw_name = item_data.get('name') or item_data.get('Name') or str(r_id)
                            name = raw_name.strip()
                            item_names_cache[str(r_id)] = name
                            successful_fetches += 1
                        self._log(f"[api] Fetched batch {i//batch_size + 1}/{((len(ids_to_fetch)-1)//batch_size)+1}: {len(fetched_items)} items")
                        batch_success = True
                        break
                    elif response.status_code == 429:
                        self._log(f"[api] Name lookup rate limited (attempt {attempt+1}); cooldown recorded.")
                        continue
                    elif response.status_code == 403 and response.headers.get('x-csrf-token'):
                        self._log(f"[api] CSRF validation failed, refreshing token...")
                        self.x_csrf_token = response.headers.get('x-csrf-token')
                        headers['x-csrf-token'] = self.x_csrf_token
                        continue
                    elif response.status_code in (401, 403):
                        self._log(f"[api] Name lookup stopped: HTTP {response.status_code}")
                        return item_names_cache
                    else:
                        self._log(f"[api] Batch fetch failed (attempt {attempt+1}): Status {response.status_code}")
                        if attempt < max_retries - 1:
                            time.sleep(1)
                            continue
                        else:
                            if response.text:
                                self._log(f"    Response: {response.text[:200]}")

                except (RequestStopped, RequestBlocked):
                    self._log("[api] Name lookup stopped or blocked; cached names retained.")
                    return item_names_cache
                except Exception as e:
                    self._log(f"[api] Error fetching batch (attempt {attempt+1}): {e}")
                    if attempt < max_retries - 1:
                        time.sleep(1)

            if not batch_success:
                failed_fetches += len(batch)

        self._log(f"Auto-fetching complete. Success: {successful_fetches}, Failed: {failed_fetches}")
        return item_names_cache

    # ------------------------------------------------------------- trade send

    def execute_trade_send(self, payload, target_username, user_id_str, trade_type,
                           record_sent, record_skipped, ccid_labels=None):
        '''POST the trade payload and run the full parity response chain.

        record_sent(user_id_str, trade_type) / record_skipped(user_id_str, trade_type)
        are called exactly where Main.py appended to self.sent_trades (+ saved).
        Returns True, False, 'TOO_MANY_REQUESTS', or 'TRADE_LIMIT'.
        '''
        if getattr(self, "stop_check", None) and self.stop_check():
            return False
        if rate.remaining(self._trade_rate_scope()) > 0:
            return "TOO_MANY_REQUESTS"
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'X-CSRF-TOKEN': self.x_csrf_token
        }
        try:
            response = self.roblox_session.post(TRADE_SEND_URL, data=json.dumps(payload), headers=headers,
                                                timeout=REQUEST_TIMEOUT)
            return self._handle_response(response, payload, headers, target_username,
                                         user_id_str, trade_type, record_sent, record_skipped,
                                         ccid_labels=ccid_labels)
        except Exception as e:
            # Ambiguous: the trade may have been created server-side before
            # the socket died. Log it as unknown (NOT a definite failure) so
            # the next run's re-send is a conscious risk, not a silent double.
            self._log(f"Trade {trade_type} AMBIGUOUS for {target_username}: {e} "
                      f"(may have sent - will retry next run)")
            import traceback
            for ln in traceback.format_exc().rstrip().splitlines():
                self._log(ln)
            return False

    def _handle_response(self, response, payload, headers, target_username,
                         user_id_str, trade_type, record_sent, record_skipped,
                         ccid_labels=None):
        '''Handle a trade POST response, performing one CSRF-refresh retry if needed.'''
        if response.status_code == 200:
            trade_id = self._extract_trade_id(response)
            record_sent(user_id_str, trade_type)
            self._log(f"Trade {trade_type} sent to {target_username} (Trade ID: {trade_id})")
            return True

        if response.status_code == 429:
            return self._classify_429(response, target_username, 'send')

        if response.status_code in (401, 403):
            # Try 2FA first; if that doesn't apply, fall through to CSRF retry below
            result = self.handle_2fa_challenge(response, payload, target_username,
                                               ccid_labels=ccid_labels, trade_type=trade_type)
            if result is True:
                record_sent(user_id_str, trade_type)
                return True
            if result in ("TOO_MANY_REQUESTS", "TRADE_LIMIT"):
                return result
            # 2FA didn't apply (no challenge header) - only CSRF-retry when
            # the 403 actually carries a fresh token (like the read path
            # does). A bare re-POST of a denied trade is never correct:
            # authorization/moderation 403s would just burn TOTP attempts.
            if response.status_code != 403 or not response.headers.get("x-csrf-token"):
                return self._handle_error_response(response, payload, target_username,
                                                   user_id_str, trade_type, record_sent,
                                                   record_skipped, ccid_labels=ccid_labels)
            if not self._refresh_csrf_token():
                return False
            headers['X-CSRF-TOKEN'] = self.x_csrf_token
            retry = self.roblox_session.post(TRADE_SEND_URL, data=json.dumps(payload), headers=headers,
                                             timeout=REQUEST_TIMEOUT)
            return self._handle_error_response(retry, payload, target_username,
                                               user_id_str, trade_type, record_sent,
                                               record_skipped, ccid_labels=ccid_labels)

        # Any other status â€” parse errors, no blind retry
        return self._handle_error_response(response, payload, target_username,
                                           user_id_str, trade_type, record_sent,
                                           record_skipped, ccid_labels=ccid_labels)

    def _handle_error_response(self, response, payload, target_username,
                               user_id_str, trade_type, record_sent, record_skipped,
                               ccid_labels=None):
        '''Parse a non-200/429/401/403 response using _parse_trade_errors.'''
        if response.status_code == 200:
            trade_id = self._extract_trade_id(response)
            record_sent(user_id_str, trade_type)
            self._log(f"Trade {trade_type} sent to {target_username} (Trade ID: {trade_id})")
            return True
        if response.status_code == 429:
            return self._classify_429(response, target_username, 'retry')
        if response.status_code in (401, 403):
            result = self.handle_2fa_challenge(response, payload, target_username,
                                               ccid_labels=ccid_labels, trade_type=trade_type)
            if result is True:
                record_sent(user_id_str, trade_type)
                return True
            return result if result in ("TOO_MANY_REQUESTS", "TRADE_LIMIT") else False

        parsed = self._parse_trade_errors(response, ccid_labels)
        self._maybe_park(response, parsed)
        if parsed == 'PRIVACY':
            self._log(f"  Skipping {target_username}: privacy settings too strict.")
            record_skipped(user_id_str, trade_type)
            return False
        if parsed == 'ON_HOLD':
            self._log(f"  Trade failed for {target_username}: items are on hold.")
            return False
        if parsed == 'TRADE_LIMIT':
            self._log(f"  Trade limit hit for {target_username}.")
            return "TRADE_LIMIT"
        if parsed:
            self._log(f"  Trade {trade_type} failed for {target_username}: {parsed}")
        else:
                self._log(f"[api] Trade {trade_type} failed for {target_username}: HTTP {response.status_code} {response.text[:150]}")
        return False

    def _maybe_park(self, response, parsed):
        '''2a: surface the failed trade's fieldData ccids to the executor so it
        can park OUR copies (ON_HOLD -> hold set, invalid -> hard exclusion).
        PRIVACY/TRADE_LIMIT carry no actionable instances of ours.'''
        if not self.park_cb or parsed in (None, "PRIVACY", "TRADE_LIMIT"):
            return
        try:
            errors = response.json().get('errors', [])
            fds = errors[0].get('fieldData') if errors else None
        except Exception:
            return
        if not fds:
            return
        raw = fds if isinstance(fds, (list, tuple)) else [fds]
        try:
            self.park_cb([str(x).strip() for x in raw if str(x).strip()], parsed)
        except Exception as e:
            self._log(f"[park] park callback failed: {e}")

    @staticmethod
    def _parse_trade_errors(response, ccid_labels=None):
        '''Return a classification string from a Roblox error response, or None.'''
        try:
            errors = response.json().get('errors', [])
            if not errors:
                return None
            err = errors[0]
            code = err.get('code')
            msg = err.get('message', '').lower()
            if code == 22 and 'privacy' in msg:
                return 'PRIVACY'
            if code == 24 and 'on hold' in msg:
                return 'ON_HOLD'
            if code == 14 and 'too many' in msg:
                return 'TRADE_LIMIT'
            base = err.get('message', 'Unknown error')
            code_str = f'[code {code}'
            labels = ccid_labels or {}
            fds = err.get('fieldData')
            if fds:
                raw = fds if isinstance(fds, (list, tuple)) else [fds]
                parts = []
                for x in raw:
                    lbl = labels.get(str(x).strip())
                    parts.append(lbl if lbl else str(x).strip())
                joined = ', '.join(parts)[:200]
                return f'{base} {code_str}, invalid instances: {joined}]'
            return f'{base} {code_str}]'
        except Exception:
            return None

    @staticmethod
    def _extract_trade_id(response):
        '''Extract trade id from v2 success payload.'''
        try:
            data = response.json()
            return data.get('tradeId')
        except Exception:
            return None

    # ------------------------------------------------------------------- 2FA

    def handle_2fa_challenge(self, original_response, payload, target_username, ccid_labels=None, trade_type=None):
        '''Full 2FA challenge flow (parity port of Main.py handle_2fa_challenge).
        Returns True, False, "TOO_MANY_REQUESTS", or "TRADE_LIMIT".'''
        if self.opt_secret is None:
            self._log("2FA challenge encountered, but no OPT secret provided.")
            return False
        if 'rblx-challenge-type' not in original_response.headers or original_response.headers['rblx-challenge-type'] != 'twostepverification':
            self._log(f"No 2FA challenge required or unexpected challenge type for {target_username}: {original_response.headers.get('rblx-challenge-type')}")
            return False

        challenge_id = original_response.headers.get('rblx-challenge-id')
        if not challenge_id:
            self._log(f"No challenge ID provided in response headers for {target_username}.")
            return False

        # Decode rblx-challenge-metadata (this try covers the decode ONLY:
        # it used to wrap the live re-POST below too, so a socket error
        # mid-POST was mislogged as a decode failure and fell through to a
        # SECOND identical trade POST at the end of this function).
        try:
            metadata = json.loads(base64.b64decode(original_response.headers.get('rblx-challenge-metadata')).decode('utf-8'))
            metadata_challenge_id = metadata.get('challengeId')
            action_type = metadata.get('actionType', 'Generic')
            self._log(f"[2FA] {target_username}: challenge required, verifying...")
        except Exception as e:
            self._log(f"2FA for {target_username}: Failed to decode rblx-challenge-metadata: {e}")
            metadata_challenge_id = challenge_id
            action_type = 'Generic'
        else:
            # If there's a mismatch, retry with fresh challenge
            if metadata_challenge_id != challenge_id:
                # Refresh CSRF token
                if not self._refresh_csrf_token():
                    self._log(f"2FA failed for {target_username}: Could not refresh X-CSRF-TOKEN.")
                    return False

                # Wait for new TOTP window (up to 30 seconds for a fresh code)
                time.sleep(2)

                # Make new trade request to get fresh challenge
                trade_headers = {
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                    'X-CSRF-TOKEN': self.x_csrf_token
                }

                session = requests.Session()
                session.cookies['.ROBLOSECURITY'] = self.roblox_cookie

                try:
                    retry_response = session.post(TRADE_SEND_URL, data=json.dumps(payload),
                                                  headers=trade_headers, timeout=REQUEST_TIMEOUT)
                except Exception as e:
                    # Ambiguous: the server may have created the trade before
                    # the socket died. Return False WITHOUT falling through:
                    # the TRADE step below would send it a second time.
                    self._log(f"2FA for {target_username}: challenge-mismatch re-POST failed "
                              f"ambiguously ({e}) - not retrying to avoid a double-send")
                    return False
                if retry_response.status_code == 200:
                    # Roblox accepted the re-POST outright - trade was created,
                    # must not treat as failure (callers record_sent on True).
                    trade_id = self._extract_trade_id(retry_response)
                    self._log(f"[2FA] {target_username}: challenge-mismatch re-POST accepted (trade ID {trade_id})")
                    return True
                if retry_response.status_code == 429:
                    return self._classify_429(retry_response, target_username, '2FA')
                if retry_response.status_code != 403 or 'rblx-challenge-id' not in retry_response.headers:
                    self._log(f"2FA retry failed for {target_username}: HTTP {retry_response.status_code}")
                    return False

                # Get new challenge details
                challenge_id = retry_response.headers.get('rblx-challenge-id')
                try:
                    metadata = json.loads(base64.b64decode(retry_response.headers.get('rblx-challenge-metadata')).decode('utf-8'))
                    metadata_challenge_id = metadata.get('challengeId')
                    action_type = metadata.get('actionType', 'Generic')
                except Exception as e:
                    self._log(f"2FA retry for {target_username}: Failed to decode rblx-challenge-metadata: {e}")
                    metadata_challenge_id = challenge_id
                    action_type = 'Generic'

        # Create a new session for 2FA
        session = requests.Session()
        session.cookies['.ROBLOSECURITY'] = self.roblox_cookie

        # Refresh CSRF token
        if not self._refresh_csrf_token():
            self._log(f"2FA failed for {target_username}: Could not refresh X-CSRF-TOKEN.")
            return False

        # Step 1: TWOSTEP - Verify 2FA code (generate fresh TOTP)
        start_time = time.time()
        otp = pyotp.TOTP(self.opt_secret).now()

        own_user_id = self.get_user_id()
        if not own_user_id:
            self._log(f"2FA failed for {target_username}: Could not resolve own user id.")
            return False
        twostep_url = f"https://twostepverification.roblox.com/v1/users/{own_user_id}/challenges/authenticator/verify"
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

        self._log(f"[2FA] {target_username}: verifying challenge")
        twostep_response = session.post(twostep_url, json=twostep_payload, headers=headers,
                                        timeout=REQUEST_TIMEOUT)

        if twostep_response.status_code != 200:
            # Handle invalid challenge ID error with one retry
            if twostep_response.status_code == 400 and "Invalid challenge ID" in twostep_response.text:
                self._log(f"2FA failed for {target_username} at TWOSTEP: Invalid challenge ID, retrying once...")

                # Wait for potential new TOTP window
                elapsed = time.time() - start_time
                if elapsed < 30:
                    wait_time = min(5, 30 - elapsed)  # Wait up to 5 seconds, but not past TOTP window
                    self._log(f"Waiting {wait_time:.1f} seconds for fresh TOTP window...")
                    self._stoppable_sleep(wait_time)

                # Generate new TOTP
                otp = pyotp.TOTP(self.opt_secret).now()

                # Refresh CSRF and retry
                if not self._refresh_csrf_token():
                    self._log(f"2FA retry failed for {target_username}: Could not refresh X-CSRF-TOKEN.")
                    return False

                headers['X-CSRF-TOKEN'] = self.x_csrf_token
                twostep_payload["code"] = otp

                twostep_response = session.post(twostep_url, json=twostep_payload, headers=headers,
                                                timeout=REQUEST_TIMEOUT)
                if twostep_response.status_code != 200:
                    self._log(f"2FA retry failed for {target_username} at TWOSTEP: HTTP {twostep_response.status_code}")
                    return False
            else:
                self._log(f"2FA failed for {target_username} at TWOSTEP: HTTP {twostep_response.status_code}")
                return False

        # Step 2: CONTINUE - Submit verification token
        verification_token = twostep_response.json().get('verificationToken')
        if not verification_token:
            self._log(f"2FA failed for {target_username}: No verification token received.")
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
        continue_response = session.post(continue_url, json=continue_payload, headers=headers,
                                             timeout=REQUEST_TIMEOUT)

        if continue_response.status_code != 200:
            self._log(f"2FA failed for {target_username} at CONTINUE: HTTP {continue_response.status_code}")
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

        trade_response = session.post(TRADE_SEND_URL, data=json.dumps(payload), headers=trade_headers,
                                         timeout=REQUEST_TIMEOUT)

        if trade_response.status_code == 200:
            trade_id = self._extract_trade_id(trade_response)
            self._log(f"Trade {trade_type} sent to {target_username} (Trade ID: {trade_id})")
            return True
        elif trade_response.status_code == 429:
            return self._classify_429(trade_response, target_username, '2FA')
        else:
            try:
                error_data = trade_response.json()
                if 'errors' in error_data:
                    for error in error_data['errors']:
                        if error.get('code') == 14 and 'too many trade requests' in error.get('message', '').lower():
                            self._log(f"2FA failed for {target_username} at TRADE: HTTP {trade_response.status_code}")
                            return "TRADE_LIMIT"
            except (json.JSONDecodeError, KeyError):
                pass
            parsed = self._parse_trade_errors(trade_response, ccid_labels)
            self._maybe_park(trade_response, parsed)
            self._log(f"2FA failed for {target_username} at TRADE: HTTP {trade_response.status_code}")
            return False
