"""Canonical trade recipe identity and deterministic source selection."""

from collections import Counter

from .naming import source_name

SOURCE_PRIORITY = {"rolimons_value": 0, "routility_value": 1,
                   "routility_usd": 2, "custom": 3}


def _counts(value):
    if isinstance(value, dict):
        pairs = value.items()
    elif isinstance(value, (list, tuple)):
        pairs = Counter(value).items()
    else:
        raise ValueError("trade side must be an ID list or quantity map")
    result = {}
    for raw_id, quantity in pairs:
        try:
            item_id = str(int(raw_id))
        except (TypeError, ValueError):
            raise ValueError("invalid asset ID") from None
        if int(item_id) <= 0 or type(quantity) is not int or quantity <= 0:
            raise ValueError("invalid trade quantity")
        result[item_id] = result.get(item_id, 0) + quantity
    return tuple(sorted(result.items(), key=lambda row: int(row[0])))


def _recipe(entry):
    if not isinstance(entry, dict):
        raise ValueError("trade entry must be an object")
    payload = entry.get("payload", entry)
    if not isinstance(payload, dict):
        raise ValueError("trade payload must be an object")
    path = entry.get("path")
    if path == "downgrade":
        offer, require = {payload["anchor_asset_id"]: 1}, payload["item_ids"]
        offer_robux = require_robux = 0
    elif path == "upgrade":
        offer, require = payload["give_ids"], {payload["get_id"]: 1}
        offer_robux, require_robux = payload.get("robux_added", 0), 0
    elif path == "custom":
        offer, require = payload["offer"], payload["require"]
        offer_robux = payload.get("offer_robux", 0)
        require_robux = payload.get("require_robux", 0)
    else:
        offer, require = payload.get("offer"), payload.get("require")
        offer_robux = payload.get("offer_robux", 0)
        require_robux = payload.get("require_robux", 0)
    if (type(offer_robux) is not int or offer_robux < 0
            or type(require_robux) is not int or require_robux < 0):
        raise ValueError("Robux amounts must be nonnegative integers")
    return (_counts(offer), offer_robux, _counts(require), require_robux)


def recipe_key(entry):
    return _recipe(entry)


def source_of(entry):
    generation = entry.get("generation") if isinstance(entry, dict) else None
    basis = generation.get("basis") if isinstance(generation, dict) else None
    if basis in SOURCE_PRIORITY:
        return basis
    return "custom" if entry.get("path") == "custom" else "rolimons_value"


def visible_entries(contributions):
    winners = {}
    first_seen = {}
    for index, entry in enumerate(contributions):
        key = recipe_key(entry)
        first_seen.setdefault(key, index)
        current = winners.get(key)
        if current is None or SOURCE_PRIORITY[source_of(entry)] < SOURCE_PRIORITY[source_of(current)]:
            winners[key] = entry
    return [winners[key] for key in sorted(winners, key=first_seen.get)]


__all__ = ["recipe_key", "source_of", "visible_entries", "source_name"]
