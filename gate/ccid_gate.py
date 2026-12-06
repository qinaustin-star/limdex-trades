r"""CCID gate: fresh instance fetch with enrichment.

Session-only exclusion sets live in core.state (session_upgrade_ccids /
session_hard_ccids) and are toggled by the wizard surfaces; nothing here
persists. Exclusions never affect downgrade generation (market pool +
blacklists + drop detection only) - they feed upgrade generation (upgrade set)
and the offering pool of the sender (hard set).
"""

import json
import os
import time

from core import state

_IMAGES_CACHE_FILE = os.path.join("item caches", "item_images_cache.json")
# Months of browsing must not grow this file without bound.
_IMAGES_CACHE_MAX = 5000
# Roblox signs thumbnail urls for 180 days (tr.rbxcdn.com/180DAY-<hash>/...),
# after which they 403. Refetch with margin so an image never dies while the
# page is open.
_IMAGES_TTL_DAYS = 170
_IMAGES_TTL_SECONDS = _IMAGES_TTL_DAYS * 86400


def image_url(value):
    """Cached value -> url string.

    Accepts the current {url, at} entry and the legacy bare-string form, so
    cache files written before the TTL existed keep working. Anything not
    cached yields "".
    """
    if isinstance(value, dict):
        return value.get("url") or ""
    return value or ""


def _image_at(value):
    if isinstance(value, dict):
        try:
            return int(value.get("at") or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def images_fresh(value, now=None):
    """False past the TTL, and for legacy entries that carry no timestamp."""
    at = _image_at(value)
    if at <= 0:
        return False
    return ((now or time.time()) - at) < _IMAGES_TTL_SECONDS


def load_images_cache():
    """Public loader so every reader uses the one path (webui/server.py used to
    open data/item_images_cache.json, a file nothing ever writes)."""
    return _load_images_cache()


_load_memo = (None, None)  # (mtime, data) - skip re-parsing ~1MB per request


def _load_images_cache():
    """Persistent thumbnail cache. Stored as {str(asset_id): {url, at}};
    corrupt/missing file silently starts empty. Memoized by file mtime."""
    global _load_memo
    try:
        mtime = os.path.getmtime(state.store_path(_IMAGES_CACHE_FILE))
    except OSError:
        return {}  # never memoize absence - a file created mid-session must be seen
    if _load_memo[0] == mtime:
        return _load_memo[1]
    try:
        with open(state.store_path(_IMAGES_CACHE_FILE), "r",
                  encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except (OSError, json.JSONDecodeError):
        data = {}
    _load_memo = (mtime, data)
    return data


def _save_images_cache(cache):
    try:
        # Evict least-recently-fetched first: insertion order would let a file
        # full of expired urls push out the live ones.
        while len(cache) > _IMAGES_CACHE_MAX:
            oldest = min(cache, key=lambda k: _image_at(cache[k]))
            cache.pop(oldest, None)
        path = state.store_path(_IMAGES_CACHE_FILE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2)
    except OSError:
        pass


def fetch_instances(client, user_id):
    """Fetch all tradable instances fresh (never cached).

    Returns list of dicts:
        {ccid, asset_id, name, serial_number, is_on_hold, rap, value,
         effective_value, is_rap_only}
    """
    details = client.fetch_rolimons_item_details()

    instances = []
    for raw in client.iter_tradable_items(user_id):
        target = raw.get("itemTarget") or {}
        asset_id = target.get("targetId")
        ccid = raw.get("collectibleItemInstanceId")
        if not ccid:
            continue

        name = raw.get("itemName") or target.get("name")
        rap = None
        value = None
        entry = details.get(str(asset_id)) if asset_id is not None else None
        if isinstance(entry, (list, tuple)):
            if len(entry) > 0 and entry[0]:
                name = name or entry[0]
            if len(entry) > 2 and isinstance(entry[2], int):
                rap = entry[2]
            if len(entry) > 3 and isinstance(entry[3], int):
                value = entry[3]

        instances.append({
            "ccid": ccid,
            "asset_id": asset_id,
            "name": name or f"ID:{asset_id}",
            "acronym": (entry[1] if entry and len(entry) > 1 else None),
            "serial_number": raw.get("serialNumber"),
            "is_on_hold": bool(raw.get("isOnHold", False)),
            "rap": rap,
            "value": value,
            "demand": entry[5] if entry and len(entry) > 5 else None,
            "effective_value": (rap if value == -1 else value),
            "is_rap_only": (value == -1),
        })

    # Thumbnails server-side (thumbnails API sends no CORS headers, so the
    # browser can never fetch these itself - CCID-Copier pattern). Cached
    # persistently in item_images_cache.json: only ids the cache cannot supply
    # are requested, which now includes entries past the TTL - an expired
    # Roblox url 403s and would otherwise be trusted forever. Misses stay
    # absent so they retry next fetch.
    cache = _load_images_cache()
    log = getattr(client, "_log", None)
    if log:
        log(f"[ImageCache] cache: {len(cache)} item images")
    missing, seen = [], set()
    now = time.time()
    for i in instances:
        aid = i["asset_id"]
        if aid is None or aid in seen:
            continue
        seen.add(aid)
        if str(aid) in cache and images_fresh(cache[str(aid)], now):
            continue
        missing.append(aid)
    if missing:
        fetched = client.fetch_thumbnails(
            missing, bundle_ids=getattr(client, "bundle_ids", None)) or {}
        if fetched:
            stamp = int(time.time())
            for key, url in fetched.items():
                cache[key] = {"url": url, "at": stamp}
            _save_images_cache(cache)
        if log:
            log(f"[ImageCache] fetched {len(fetched)}/{len(missing)} new thumbnails")
    for inst in instances:
        inst["image_url"] = image_url(cache.get(str(inst["asset_id"])))
    return instances


def get_excluded_ccids(scope="hard"):
    """Session exclusion set ('upgrade' | 'hard'). In-memory only."""
    return set(state.session_upgrade_ccids if scope == "upgrade"
               else state.session_hard_ccids)


def apply_exclusions(instances, excluded_ccids=None):
    """Split instances into (kept, excluded) lists (explicit set or hard session set)."""
    if excluded_ccids is None:
        excluded_ccids = get_excluded_ccids()
    kept = []
    excluded = []
    for inst in instances:
        if inst["ccid"] in excluded_ccids:
            excluded.append(inst)
        else:
            kept.append(inst)
    return kept, excluded
