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
_LEADING_DIGITS_RE = re.compile(r"^\d+")
_DIGIT_WORDS = {"0": "Zero", "1": "One", "2": "Two", "3": "Three", "4": "Four",
                "5": "Five", "6": "Six", "7": "Seven", "8": "Eight", "9": "Nine"}
_SOURCE_SUFFIX_RE = re.compile(r"~(?:ROL-V|RT-V|RT-USD|CUS)~[1-9][0-9]*$")


def strip_source_suffix(name):
    return _SOURCE_SUFFIX_RE.sub("", str(name))


def legacy_history_name(name):
    text = str(name)
    if text.endswith(":SKIPPED"):
        text = text[:-len(":SKIPPED")]
    return strip_source_suffix(text)


def source_name(legacy_name, source, unique_number):
    tags = {"rolimons_value": "ROL-V", "routility_value": "RT-V",
            "routility_usd": "RT-USD", "custom": "CUS"}
    if source not in tags or type(unique_number) is not int or unique_number < 1:
        raise ValueError("invalid source tag")
    return f"{strip_source_suffix(legacy_name)}~{tags[source]}~{unique_number}"


def _letter_first(text):
    """Spell out leading digits ('8BitHPBar' -> 'EightBitHPBar').

    The group regex ^([A-Za-z]+)(\\d+)? eats leading digits as the
    importance rank, so digit-leading displays collapse every such item
    into one group (silently skipping their trades). A bare letter
    prefix is NOT enough - the digit run right after it still parses as
    importance, so different items would still share group+importance.
    """
    if not text:
        return "X"
    m = _LEADING_DIGITS_RE.match(text)
    if not m:
        return text
    return "".join(_DIGIT_WORDS[d] for d in m.group(0)) + text[m.end():]


def _display(item):
    """Acronym if present, else sanitized full name; always letter-first."""
    acronym = (item.get("acronym") or "").strip()
    if acronym:
        return _letter_first(acronym)
    return _letter_first(_SANITIZE_RE.sub("", (item.get("name") or "")))


def preferred_acronym(item, routility_row=None):
    """Prefer Rolimons, then an explicitly matching RoUtility item identity."""
    primary = item.get("acronym")
    if isinstance(primary, str) and primary.strip():
        return primary.strip()
    row = routility_row if isinstance(routility_row, dict) else {}
    item_id = str(item.get("id", ""))
    if row.get("id") is not None and str(row["id"]) != item_id:
        return ""
    if row.get("bundleId") is not None and str(row["bundleId"]) != item_id:
        return ""
    if item.get("is_bundle") and not (str(row.get("id")) == item_id and str(row.get("bundleId")) == item_id):
        return ""
    fallback = row.get("acr")
    return fallback.strip() if isinstance(fallback, str) else ""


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
    trade_type_name = strip_source_suffix(trade_type_name)
    m = re.match(r"^([A-Za-z]+)(\d+)?", str(trade_type_name))
    if not m:
        return str(trade_type_name), 1000000000
    group = m.group(1)
    importance = int(m.group(2)) if m.group(2) else 1000000000
    if group.lower() == "upg" and m.group(2):
        group = str(trade_type_name)
    return group, importance
