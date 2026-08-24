r"""CCID gate: fresh instance fetch with enrichment.

Session-only exclusion sets live in core.state (session_upgrade_ccids /
session_hard_ccids) and are toggled by the wizard surfaces; nothing here
persists. Exclusions never affect downgrade generation (market pool +
blacklists + drop detection only) - they feed upgrade generation (upgrade set)
and the offering pool of the sender (hard set).
"""

from core import state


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
    # browser can never fetch these itself - CCID-Copier pattern).
    thumbs = client.fetch_thumbnails([i["asset_id"] for i in instances])
    for inst in instances:
        inst["image_url"] = thumbs.get(str(inst["asset_id"]), "")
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
