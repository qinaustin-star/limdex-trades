r"""CCID exclusion gate.

The user-facing purpose (user decision #9/#18 context): UAIDs are not
compatible with the newer trade APIs - per-instance CCIDs are required to
exclude specific copies (on-hold ones, rare serials) from finding AND sending.
The wizard shows this gate fresh before every finder run and again before the
send pass; previously excluded instances come back pre-checked.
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


def get_excluded_ccids():
    """Excluded CCID set from the persisted store."""
    return set(state.load_exclusions())


def set_excluded(ccid, excluded):
    """Add or remove one CCID in the persisted store."""
    if excluded:
        state.add_exclusion(ccid)
    else:
        state.remove_exclusion(ccid)


def apply_exclusions(instances, excluded_ccids=None):
    """Split instances into (kept, excluded) lists.

    Used by both finders (pre-search pool) and the send pass (final strip).
    """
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
