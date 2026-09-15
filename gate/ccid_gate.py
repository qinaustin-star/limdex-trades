r"""CCID gate: fresh instance fetch with enrichment.

Session-only exclusion sets live in core.state (session_upgrade_ccids /
session_hard_ccids) and are toggled by the wizard surfaces; nothing here
persists. Exclusions never affect downgrade generation (market pool +
blacklists + drop detection only) - they feed upgrade generation (upgrade set)
and the offering pool of the sender (hard set).
"""

import json
import os

from core import state

_IMAGES_CACHE_FILE = os.path.join("item caches", "item_images_cache.json")


def _load_images_cache():
    """Persistent {str(asset_id): thumbnail_url} (item_names_cache parity:
    corrupt/missing file silently starts empty)."""
    try:
        with open(state.store_path(_IMAGES_CACHE_FILE), "r",
                  encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_images_cache(cache):
    try:
        path = state.store_path(_IMAGES_CACHE_FILE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2)
    except OSError:
        pass


def fetch_instances(client, user_id):
    """Fetch all tradable instances fresh (never cached).

    Returns list of dicts:
        {ccid, asset_id, name, serial_number, is_on_hold, rap, value}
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
        })

    # Thumbnails server-side (thumbnails API sends no CORS headers, so the
    # browser can never fetch these itself - CCID-Copier pattern). Cached
    # persistently in item_images_cache.json: only ids missing from the
    # cache are requested; misses stay absent so they retry next fetch.
    cache = _load_images_cache()
    log = getattr(client, "_log", None)
    if log:
        log(f"[ImageCache] cache: {len(cache)} item images")
    missing, seen = [], set()
    for i in instances:
        aid = i["asset_id"]
        if aid is None or aid in seen:
            continue
        seen.add(aid)
        if str(aid) not in cache:
            missing.append(aid)
    if missing:
        fetched = client.fetch_thumbnails(
            missing, bundle_ids=getattr(client, "bundle_ids", None)) or {}
        cache.update(fetched)
        _save_images_cache(cache)
        if log:
            log(f"[ImageCache] fetched {len(fetched)}/{len(missing)} new thumbnails")
    for inst in instances:
        inst["image_url"] = cache.get(str(inst["asset_id"]), "")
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
