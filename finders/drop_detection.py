r"""Drop Detection Module (unified single copy).

Ported at parity from Trade Maker\Trade Makers\Upgrade Maker\drop_detection\
drop_detection.py (the canonical shared copy - the Downgrade Maker duplicate
is retired by this port).

Detects items that are likely about to drop in value by comparing their RAP
and best_price against the previous value tier from Values.txt.

Differences from source (structural only, zero behavior change):
- No sys.path hack: `from rolimons import ...` resolves through the
  core/__init__.py shim to the vendored core\rolimons copy.
- Values.txt lives in the app data dir (seeded verbatim from the original
  drop_detection folder on first use) instead of beside this module.
- dropped_items log lands in the data dir too.
"""

import asyncio
import os
import shutil
import time
from typing import Dict, List, Optional, Set, Tuple

from core.config import data_dir

# webui injects dual_log so finder output reaches the UI log too (not just
# app.log); bare `log(...)` calls below resolve here at call time.
log = print

# Legacy seed locations (checked in order; first existing file wins).
_VALUES_SEED_CANDIDATES = (
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..",
        "Trade Maker", "Trade Makers", "Upgrade Maker",
        "drop_detection", "Values.txt",
    ),
)


def values_file_path() -> str:
    return os.path.join(data_dir(), "Values.txt")


# Why the last apply_drop_detection run skipped filtering (None = it ran, or
# was toggled off). Surfaced in the send-tab export so silent no-ops are visible.
last_skip_reason: Optional[str] = None


def last_real_error() -> Optional[str]:
    """The last REAL drop-detection failure, or None.

    None means it ran, was toggled off, or only hit the benign
    'no price_ranges' skip (which is not an error).
    """
    reason = last_skip_reason
    return None if not reason or reason == "no price_ranges in config" else reason


def ensure_values_file() -> str:
    """Return path to a usable Values.txt, seeding the data dir if needed."""
    path = values_file_path()
    if os.path.exists(path):
        return path
    for candidate in _VALUES_SEED_CANDIDATES:
        candidate = os.path.abspath(candidate)
        if os.path.exists(candidate):
            shutil.copyfile(candidate, path)
            log(f"[Drop Detection] Seeded Values.txt from: {candidate}")
            return path
    return path  # Missing everywhere; parse_values_file raises a clear error.


# ---------------------------------------------------------------------------
# Values.txt Parsing (verbatim)
# ---------------------------------------------------------------------------

def parse_values_file(values_path: str) -> List[int]:
    """
    Parse Values.txt and return a validated, sorted list of integer value tiers.

    Expects a comma-separated list of integers on one line, e.g.:
        4500, 5000, 6000, 7000, ...

    Raises:
        FileNotFoundError: If Values.txt is not found at the given path.
        ValueError:        If the file is empty, contains non-integer values,
                           values are not in ascending order, or no valid values
                           are found after parsing.
    """
    if not os.path.exists(values_path):
        raise FileNotFoundError(
            f"[Drop Detection] Values.txt not found at: {values_path}\n"
            f"  Please place Values.txt in the data directory."
        )

    with open(values_path, "r", encoding="utf-8") as f:
        raw = f.read().strip()

    if not raw:
        raise ValueError("[Drop Detection] Values.txt is empty.")

    # Split on commas, strip whitespace from each token
    tokens = [t.strip() for t in raw.split(",") if t.strip()]

    if not tokens:
        raise ValueError("[Drop Detection] Values.txt contains no parseable values.")

    # Parse to integers
    parsed = []
    for token in tokens:
        try:
            parsed.append(int(token))
        except ValueError:
            raise ValueError(
                f"[Drop Detection] Non-integer value found in Values.txt: '{token}'\n"
                f"  Values.txt must contain only comma-separated integers."
            )

    # Validate positive
    for v in parsed:
        if v <= 0:
            raise ValueError(
                f"[Drop Detection] Non-positive value found in Values.txt: {v}\n"
                f"  All values must be positive integers."
            )

    # Remove duplicates while preserving order, then sort
    seen = set()
    deduped = []
    for v in parsed:
        if v not in seen:
            seen.add(v)
            deduped.append(v)
    deduped.sort()

    # Validate ascending order (after dedup the sort enforces it, but we check
    # the original order to warn if user accidentally had them out of order)
    for i in range(1, len(parsed)):
        if parsed[i] < parsed[i - 1]:
            raise ValueError(
                f"[Drop Detection] Values.txt values are not in ascending order "
                f"(found {parsed[i]} after {parsed[i-1]}).\n"
                f"  Please list values from lowest to highest."
            )

    return deduped


# ---------------------------------------------------------------------------
# Value Tier Helpers (verbatim)
# ---------------------------------------------------------------------------

def get_previous_value_tier(item_value: int, value_tiers: List[int]) -> Optional[int]:
    """
    Return the largest tier that is strictly less than item_value.
    Returns None if item_value is at or below the first tier.
    """
    prev = None
    for tier in value_tiers:
        if tier < item_value:
            prev = tier
        else:
            break
    return prev


def parse_price_range_key(range_key: str) -> Tuple[int, int]:
    """
    Parse a price range string like '5001-20000' into (5001, 20000).

    Raises:
        ValueError: If the format is invalid.
    """
    parts = range_key.split("-")
    if len(parts) != 2:
        raise ValueError(
            f"[Drop Detection] Invalid price range key format: '{range_key}'. "
            f"Expected format: 'low-high' (e.g. '5001-20000')."
        )
    try:
        low = int(parts[0].strip())
        high = int(parts[1].strip())
    except ValueError:
        raise ValueError(
            f"[Drop Detection] Non-integer bounds in price range key: '{range_key}'."
        )
    return low, high


def get_tolerance_for_value(
    item_value: int,
    price_ranges: Dict[str, int],
    max_threshold: int
) -> Optional[int]:
    """
    Return the tolerance (absolute integer) for the price range that contains
    item_value.

    Returns None if item_value exceeds max_threshold (no check needed) or if
    no price range covers item_value.
    """
    if item_value > max_threshold:
        return None

    for range_key, tolerance in price_ranges.items():
        try:
            low, high = parse_price_range_key(range_key)
        except ValueError:
            continue
        if low <= item_value <= high:
            return int(tolerance)

    return None  # No range covers this value - skip the item


# ---------------------------------------------------------------------------
# Drop Check Logic (verbatim)
# ---------------------------------------------------------------------------

def is_drop_candidate(
    rap: int,
    best_price: int,
    prev_tier: int,
    tolerance: int
) -> Tuple[bool, str, str]:
    """
    Apply the three drop-detection checks.

    Returns (is_flagged, reason_string, category).
    """
    # Check 1: Both RAP and best_price are below the previous tier
    if rap < prev_tier and best_price < prev_tier:
        return True, (
            f"RAP ({rap:,}) and best_price ({best_price:,}) "
            f"both below previous tier ({prev_tier:,})"
        ), "both"

    # Check 2: RAP is fine but best_price is too far below the previous tier
    if rap >= prev_tier and best_price < (prev_tier - tolerance):
        return True, (
            f"RAP ({rap:,}) >= prev_tier ({prev_tier:,}) but "
            f"best_price ({best_price:,}) < prev_tier - tolerance "
            f"({prev_tier - tolerance:,})"
        ), "best_price"

    # Check 3: best_price is fine but RAP is too far below the previous tier
    if best_price >= prev_tier and rap < (prev_tier - tolerance):
        return True, (
            f"best_price ({best_price:,}) >= prev_tier ({prev_tier:,}) but "
            f"RAP ({rap:,}) < prev_tier - tolerance ({prev_tier - tolerance:,})"
        ), "rap"

    return False, "", "none"


# ---------------------------------------------------------------------------
# Wrapper: Fetch Best Prices
# ---------------------------------------------------------------------------

async def _fetch_best_prices_async() -> Dict[int, int]:
    """Internal async function to call the rolimons wrapper."""
    from rolimons import generic_item_info  # type: ignore  # vendored core copy
    all_items = await generic_item_info()
    result = {}
    for item_id_raw, item in all_items.items():
        try:
            if ":" in item_id_raw:
                item_id = int(item_id_raw.split(":", 1)[1])
            else:
                item_id = int(item_id_raw)
            bp = item.best_price
            if bp is not None and bp > 0:
                result[item_id] = int(bp)
        except (ValueError, AttributeError):
            continue
    return result


# Session-lifetime cache: fetched once per process, gone when it closes.
_best_prices_cache: Optional[Dict[int, int]] = None
_best_prices_ts: float = 0.0


def fetch_best_prices() -> Optional[Dict[int, int]]:
    """
    Synchronous wrapper around the async rolimons generic_item_info() call.
    asyncio.run creates a fresh loop per call-site thread - never share a
    loop across threads (Flask request threads each get their own).
    Cached for the lifetime of the process (combo popups re-fire this per
    generation; best prices are raw market data and don't need refreshing).
    Returns dict of {item_id: best_price} or None on failure.
    """
    global _best_prices_cache, _best_prices_ts
    if _best_prices_cache is not None:
        log(f"[Drop Detection] Using cached best prices "
              f"(age {int(time.time() - _best_prices_ts)}s)")
        return _best_prices_cache
    try:
        result = asyncio.run(_fetch_best_prices_async())
    except Exception as e:
        log(f"[Drop Detection] ERROR: Failed to fetch best prices from Rolimons wrapper: {e}")
        return None
    _best_prices_cache = result
    _best_prices_ts = time.time()
    return result


# ---------------------------------------------------------------------------
# Core: apply_drop_detection
# ---------------------------------------------------------------------------

def apply_drop_detection(
    items: Dict[int, dict],
    dd_config: dict,
    already_blacklisted: Set[int],
    status: Optional[dict] = None,
    *,
    value_tiers: Optional[List[int]] = None,
) -> Dict[int, dict]:
    """
    Apply drop detection to a dict of items and return the filtered dict.

    Items are removed from the returned dict if they fail any drop check.
    Already-blacklisted items and drop-whitelisted items are untouched.
    Items above max_value_threshold are skipped (always kept).

    Args:
        items:               Dict of {item_id: item_data} to filter.
        dd_config:           The 'drop_detection' block from config.
        already_blacklisted: Set of IDs already blacklisted by the main config
                             (used to avoid double-logging).
        status:              Optional caller-owned dict populated for this
                             invocation only: state ('disabled', 'applied',
                             'incomplete', 'failed'), reason,
                             best_prices_fetched_at, eligible_count,
                             checked_count, missing_best_price_count.

    Returns:
        Filtered dict with drop candidates removed.
    """
    # ---- Feature toggle ----
    global last_skip_reason
    if status is None:
        status = {}
    status.update({
        "state": "disabled", "reason": None, "best_prices_fetched_at": None,
        "eligible_count": 0, "checked_count": 0,
        "missing_best_price_count": 0,
    })
    if not dd_config.get("enabled", False):
        last_skip_reason = None
        return items

    log("\n[Drop Detection] Running drop detection filter...")

    # ---- Load config values ----
    drop_whitelist: Set[int] = set(dd_config.get("drop_whitelist", []))
    max_threshold: int = int(dd_config.get("max_value_threshold", 100_000))
    price_ranges: Dict[str, int] = dd_config.get("price_ranges", {})
    log_file_name: str = dd_config.get("log_file", "dropped_items.txt")
    log_path = os.path.join(data_dir(), log_file_name)

    if not price_ranges:
        log("[Drop Detection] WARNING: No price_ranges defined in config. Skipping.")
        status["state"] = "incomplete"
        status["reason"] = "no price_ranges in config"
        last_skip_reason = status["reason"]
        return items

    if value_tiers is None:
        # ---- Parse Values.txt (legacy Rolimons path) ----
        values_path = ensure_values_file()
        try:
            value_tiers = parse_values_file(values_path)
        except (FileNotFoundError, ValueError) as e:
            log(f"[Drop Detection] ERROR: {e}")
            log("[Drop Detection] Aborting drop detection. No items have been removed.")
            status["state"] = "failed"
            status["reason"] = f"could not load value tiers ({e})"
            last_skip_reason = status["reason"]
            return items
    else:
        value_tiers = sorted({int(value) for value in value_tiers if int(value) > 0})
        if not value_tiers:
            status["state"] = "incomplete"
            status["reason"] = "no explicit value tiers available"
            last_skip_reason = status["reason"]
            return items

    log(f"[Drop Detection] Loaded {len(value_tiers)} value tiers from Values.txt.")

    # ---- Fetch best prices from wrapper ----
    log("[Drop Detection] Fetching best prices from Rolimons wrapper...")
    best_prices = fetch_best_prices()
    if best_prices is None:
        log("[Drop Detection] Could not fetch best prices. Skipping drop detection.")
        status["state"] = "failed"
        status["reason"] = "best-price fetch failed"
        last_skip_reason = status["reason"]
        return items

    log(f"[Drop Detection] Fetched best prices for {len(best_prices):,} items.")
    last_skip_reason = None  # checks are actually running this generation
    status["state"] = "applied"
    status["best_prices_fetched_at"] = _best_prices_ts or None

    # ---- Open log file (overwrite previous run) ----
    try:
        log_file = open(log_path, "w", encoding="utf-8")
    except OSError as e:
        log(f"[Drop Detection] WARNING: Could not open log file '{log_path}': {e}")
        log_file = None

    # ---- Run checks ----
    passed = {}
    dropped_count = 0
    dropped_projected = 0
    dropped_both = 0
    dropped_best_price = 0
    dropped_rap = 0

    skipped_no_tier = 0
    skipped_no_best_price = 0
    skipped_above_threshold = 0
    skipped_whitelisted = 0

    for item_id, item in items.items():

        # Skip items already blacklisted by main config (don't double-log)
        if item_id in already_blacklisted:
            passed[item_id] = item
            continue

        # Skip items on the drop whitelist
        if item_id in drop_whitelist:
            skipped_whitelisted += 1
            passed[item_id] = item
            continue

        # Skip unvalued (RAP-only) items if the data is available
        if not item.get("is_valued", True):
            passed[item_id] = item
            continue

        item_value: int = item.get("value", 0)
        item_name: str = item.get("name", f"ID:{item_id}")

        # Skip items above the max threshold
        if item_value > max_threshold:
            skipped_above_threshold += 1
            passed[item_id] = item
            continue

        # Determine tolerance for this item's price range
        tolerance = get_tolerance_for_value(item_value, price_ranges, max_threshold)
        if tolerance is None:
            # No range covers this item - skip the check, keep the item
            passed[item_id] = item
            continue

        # Find the previous value tier
        prev_tier = get_previous_value_tier(item_value, value_tiers)
        if prev_tier is None:
            # Item is at or below the lowest tier - no previous tier, skip check
            skipped_no_tier += 1
            passed[item_id] = item
            continue

        # Get best price from wrapper data
        status["eligible_count"] += 1
        best_price = best_prices.get(item_id)
        if best_price is None:
            # No best price data available - skip check, keep item
            status["missing_best_price_count"] += 1
            skipped_no_best_price += 1
            passed[item_id] = item
            continue
        status["checked_count"] += 1

        rap: int = item.get("rap", 0)

        # ---- Special Case: Projected Items ----
        # Discard RAP check. Only flag if best_price is below prev_tier (no threshold).
        if item.get("is_projected", False):
            if best_price < prev_tier:
                dropped_count += 1
                dropped_projected += 1
                if log_file:
                    log_file.write(
                        f"{item_name} (value: {item_value:,}) [PROJECTED] - "
                        f"best_price ({best_price:,}) below prev_tier ({prev_tier:,})\n"
                    )
            else:
                passed[item_id] = item
            continue

        # Run the three-check drop detection for non-projected items
        flagged, reason, category = is_drop_candidate(rap, best_price, prev_tier, tolerance)

        if flagged:
            dropped_count += 1
            if category == "both":
                dropped_both += 1
            elif category == "best_price":
                dropped_best_price += 1
            elif category == "rap":
                dropped_rap += 1

            # Write to log file: name, value, and reason
            if log_file:
                log_file.write(f"{item_name} (value: {item_value:,}) - {reason}\n")
        else:
            passed[item_id] = item

    # ---- Close log file ----
    if log_file:
        log_file.close()

    # ---- Summary ----
    log(f"[Drop Detection] Complete.")
    log(f"  Items checked:              {len(items):,}")
    log(f"  Items dropped:              {dropped_count:,}")
    if dropped_count > 0:
        log(f"    - Due to RAP:             {dropped_rap:,}")
        log(f"    - Due to Best Price:      {dropped_best_price:,}")
        log(f"    - Due to Both:            {dropped_both:,}")
        if dropped_projected > 0:
            log(f"    - Due to Projected:       {dropped_projected:,}")
    log(f"  Drop-whitelisted (kept):    {skipped_whitelisted:,}")
    log(f"  Above threshold (kept):     {skipped_above_threshold:,}")
    log(f"  No previous tier (kept):    {skipped_no_tier:,}")
    log(f"  No best price data (kept):  {skipped_no_best_price:,}")
    log(f"  Items remaining:            {len(passed):,}")
    if dropped_count > 0:
        log(f"  Dropped items logged to:    {log_path}")

    if not best_prices:
        status["state"] = "incomplete"
        status["reason"] = "best-price map empty"
    elif status["missing_best_price_count"]:
        status["state"] = "incomplete"
        status["reason"] = (
            f"{status['missing_best_price_count']} of "
            f"{status['eligible_count']} eligible items missing "
            "best-price data")

    return passed
