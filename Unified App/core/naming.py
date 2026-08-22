r'''Trade-group naming for the Unified App.

User-specified scheme (draft decision #17/#18):
- Downgrade groups: "Down" + item acronym (fallback: FULL item name) + rank.
  Rank is 1-based WITHIN that base item's generated set (5 trades for one item
  -> ranks 1..5). Multi-item combos are named from the OFFERED BASE ITEM only
  ("the item that is actually getting downgraded from my inventory"), never
  from received combo pieces.
- Upgrade groups: "Up" + acronym/full name of the TARGET item being upgraded
  to + same rank rule.
- Full names are sanitized by stripping every non-alphanumeric character so
  group names stay parseable by the old sheet regex (^([A-Za-z]+)(\d+)?).
'''

import re

_SANITIZE_RE = re.compile(r"[^A-Za-z0-9]")


def _display(item):
    """Acronym if present, else sanitized full name."""
    acronym = (item.get("acronym") or "").strip()
    if acronym:
        return acronym
    return _SANITIZE_RE.sub("", (item.get("name") or ""))


def down_name(base_item, rank):
    """Name a downgrade trade from its offered base item, e.g. DownSTF4."""
    return f"Down{_display(base_item)}{int(rank)}"


def up_name(target_item, rank):
    """Name an upgrade trade from its target item, e.g. UpSTF1."""
    return f"Up{_display(target_item)}{int(rank)}"


def parse_trade_group(trade_type_name):
    r"""VERBATIM port of Trade Bot Main.py parse_trade_group (lines 865-874).

    Regex ^([A-Za-z]+)(\d+)? on str(name): letters = group, trailing digits =
    importance (default 1000000000 when absent). SPECIAL CASE: a numbered name
    starting with 'upg' (case-insensitive) is its OWN independent group - the
    full original string is returned as the group ('upg1' != 'upg2' != 'upg').
    Returns (group, importance).
    """
    m = re.match(r"^([A-Za-z]+)(\d+)?", str(trade_type_name))
    if not m:
        return str(trade_type_name), 1000000000
    group = m.group(1)
    importance = int(m.group(2)) if m.group(2) else 1000000000
    if group.lower() == "upg" and m.group(2):
        group = str(trade_type_name)
    return group, importance
