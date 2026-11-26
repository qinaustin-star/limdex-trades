r'''Combo finder rework for the Unified App (plan todo 5).

User-facing changes vs Trade Maker\Downgrade Maker\rolimons_combo_finder.py:
- Values come from the USER, typed per inventory item in the UI. There is NO
  autofill from Rolimons: an item with a blank value simply does not exist for
  the search.
- Targets arrive as {2: int|None, 3: int|None, 4: int|None}; a blank target
  means that combo size generates NOTHING. One call covers all requested sizes.
- Every generated trade is NAMED from its OFFERED BASE ITEM - "the item that
  is actually getting downgraded from my inventory" (user decision #18): the
  highest-value member of the offer (ties -> lowest id), never a received
  piece. Ranks are 1-based WITHIN each base item's generated set.

Matching preserves source order and replacement semantics using a pair-sum
index instead of exhaustively scanning every four-item combination.
Filtering order also matches the source: whitelist wins over blacklist,
then max_item_value, then value > max(target) pre-filter.
'''

from itertools import combinations_with_replacement
from bisect import bisect_left, bisect_right
from decimal import Decimal, getcontext
from math import gcd

from core.naming import down_name


def _filter_pool(items, blacklisted_ids, whitelisted_ids, exclude_bundles,
                 max_item_value, max_target):
    """Source filter_items() semantics applied to UI-typed items."""
    use_whitelist = bool(whitelisted_ids)
    blacklisted = set(blacklisted_ids or [])
    whitelisted = set(whitelisted_ids or [])
    pool = []
    for item in items:
        value = item.get("value_typed")
        if value is None:
            continue  # blank value = not participating (user rule: no autofill)
        item_id = item["id"]
        if use_whitelist:
            if item_id not in whitelisted:
                continue
        elif item_id in blacklisted:
            continue
        if value > max_target:
            continue
        if max_item_value is not None and value > max_item_value:
            continue
        if exclude_bundles and item.get("is_bundle"):
            continue
        pool.append(item)
    return pool


def _base_of(combo):
    """Highest-value member wins; ties broken by lowest id (deterministic)."""
    return max(combo, key=lambda it: (it["value_typed"], -it["id"]))


def _exact_units(values, target, size):
    """Lossless integer search units, or None when original arithmetic must apply."""
    amounts = [*values, target]
    if all(type(v) is int for v in amounts):
        return values, target
    if not all(type(v) in (int, Decimal) for v in amounts):
        return None
    decimals = [v if isinstance(v, Decimal) else Decimal(v) for v in amounts]
    if any(not v.is_finite() for v in decimals):
        return None
    places = max(0, *(-v.as_tuple().exponent for v in decimals))
    ctx = getcontext()
    # Retain the original rounded-context behavior for unusual Decimal callers.
    if places > 6 or -places < ctx.Emin or any(
            v.adjusted() + places + 2 > ctx.prec or v.adjusted() + 1 > ctx.Emax
            for v in decimals):
        return None
    scale = 10 ** places
    units = []
    for value in amounts:
        numerator, denominator = value.as_integer_ratio()
        units.append(numerator * scale // denominator)
    if max(abs(v) for v in units) * (size + 1) >= 10 ** ctx.prec:
        return None
    return units[:-1], units[-1]


def _combo_indices(values, size, target):
    """Yield sorted-index matches in the original encounter order."""
    exact = _exact_units(values, target, size)
    if exact is None:
        pairs = {}
        for i, value in enumerate(values):
            for j in range(i, len(values)):
                pairs.setdefault(value + values[j], []).append((i, j))
        for prefix in combinations_with_replacement(range(len(values)), size - 2):
            matches = pairs.get(target - sum(values[i] for i in prefix), [])
            start = bisect_left(matches, (prefix[-1] if prefix else 0, -1))
            for pair in matches[start:]:
                yield (*prefix, *pair)
        return
    values, target = exact
    step = gcd(*values)
    if step and target % step:
        return
    n = len(values)
    if size == 2:
        for i, value in enumerate(values):
            for j in range(bisect_left(values, target - value, i),
                           bisect_right(values, target - value, i)):
                yield (i, j)
        return
    if size == 3:
        for a, first in enumerate(values):
            for b in range(a, bisect_right(values, (target - first) // 2)):
                remainder = target - first - values[b]
                for c in range(bisect_left(values, remainder, b), bisect_right(values, remainder, b)):
                    yield (a, b, c)
        return
    pairs = {}
    low, high = target - 2 * values[-1], target - 2 * values[0]
    for i, value in enumerate(values):
        for j in range(max(i, bisect_left(values, low - value)),
                       bisect_right(values, high - value)):
            pairs.setdefault(value + values[j], []).append((i, j))
    for a, first in enumerate(values):
        if 4 * first > target:
            break
        for b in range(max(a, bisect_left(values, target - first - 2 * values[-1])),
                       bisect_right(values, (target - first) // 3)):
            matches = pairs.get(target - first - values[b], [])
            start = bisect_left(matches, (b, -1))
            for pair in matches[start:]:
                yield (a, b, *pair)


def generate_combos(items, targets, blacklisted_ids=None, whitelisted_ids=None,
                    exclude_bundles=True, max_item_value=None):
    """Generate all 2/3/4-item combos hitting their size targets.

    items:  [{id, name, acronym, value_typed, [rap], [demand], [is_bundle]}]
    targets: {2: int|None, 3: int|None, 4: int|None} - None/blank skips size.
    Returns: [{group_name, size, item_ids, base_id, base_name, total_value}]
    """
    active_targets = {size: targets[size] for size in (2, 3, 4)
                      if targets.get(size) is not None}
    if not active_targets:
        return []

    max_target = max(active_targets.values())
    pool = _filter_pool(items, blacklisted_ids, whitelisted_ids,
                        exclude_bundles, max_item_value, max_target)

    sorted_items = sorted(pool, key=lambda x: (x["value_typed"], x["id"]))

    # Generate at source parity, tagging each combo with its base.
    raw = []  # (size, item_ids_sorted, base_item, total_value)
    for combo_size in (2, 3, 4):
        target = active_targets.get(combo_size)
        if target is None:
            continue  # blank size target generates NOTHING
        eligible = [it for it in sorted_items if it["value_typed"] <= target]
        if not eligible or not (combo_size * eligible[0]["value_typed"] <= target
                                <= combo_size * eligible[-1]["value_typed"]):
            continue
        for indices in _combo_indices([it["value_typed"] for it in eligible], combo_size, target):
            combo = tuple(eligible[i] for i in indices)
            total_value = sum(it["value_typed"] for it in combo)
            item_ids = sorted(it["id"] for it in combo)
            raw.append((combo_size, item_ids, _base_of(combo), total_value))

    # Group per base, rank 1-based within each base's set (encounter order).
    ranks = {}
    results = []
    for size, item_ids, base, total_value in raw:
        key = base["id"]
        ranks[key] = ranks.get(key, 0) + 1
        results.append({
            "group_name": down_name({"name": base.get("name"),
                                     "acronym": base.get("acronym")},
                                    ranks[key]),
            "size": size,
            "item_ids": item_ids,
            "base_id": key,
            "base_name": base.get("name"),
            "total_value": total_value,
        })
    return results
