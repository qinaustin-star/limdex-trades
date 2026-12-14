"""Optional local CSV metrics. Freeze eligibility before matching each run."""
import csv
import io
import os
from pathlib import Path
import re

from core import config, state

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 50000
MAX_INTEGER = (1 << 53) - 1
FIELDS = ("inventory_value", "trade_ads")
HEADER = ("user_id", *FIELDS)
BOUNDS = tuple(f"{side}_{field}" for field in FIELDS for side in ("min", "max"))
KEYS = frozenset((*BOUNDS, "include_unknown_recipients"))


class MetricsError(ValueError):
    """Safe to display. Never include file contents or paths."""


def path():
    return Path(state.store_path("recipient_metrics.csv"))


def validate(filters):
    if type(filters.get("include_unknown_recipients", False)) is not bool:
        raise MetricsError("The missing recipient data option must be on or off.")
    for field in FIELDS:
        low, high = filters.get("min_" + field), filters.get("max_" + field)
        for value in (low, high):
            if value is not None and (type(value) is not int or not 0 <= value <= MAX_INTEGER):
                raise MetricsError("Recipient limits must be non-negative whole numbers or blank.")
        if low is not None and high is not None and low > high:
            raise MetricsError(f"Minimum {field.replace('_', ' ')} cannot exceed the maximum.")


def enabled(filters):
    return any(filters.get(key) is not None for key in BOUNDS)


def parse(data):
    if len(data) > MAX_BYTES:
        raise MetricsError("Choose a CSV of at most 2 MiB.")
    rows = {}
    try:
        reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
        if tuple(next(reader, ())) != HEADER:
            raise MetricsError("Expected CSV header user_id,inventory_value,trade_ads.")
        for row in reader:
            if not row:
                continue
            if len(rows) >= MAX_ROWS:
                raise MetricsError("Import at most 50,000 recipients.")
            if len(row) != 3 or not re.fullmatch(r"[1-9][0-9]{0,18}", row[0]):
                raise MetricsError(f"Check the ID and column count on line {reader.line_num}.")
            if row[0] in rows:
                raise MetricsError(f"Duplicate user ID on line {reader.line_num}.")
            if not any(row[1:]):
                raise MetricsError(f"Enter at least one metric on line {reader.line_num}.")
            for cell in row[1:]:
                if cell and (not re.fullmatch(r"[0-9]{1,16}", cell) or int(cell) > MAX_INTEGER):
                    raise MetricsError(f"Expected a non-negative whole number on line {reader.line_num}.")
            rows[row[0]] = tuple(int(cell) if cell else None for cell in row[1:])
    except (UnicodeError, csv.Error):
        raise MetricsError("Choose a valid UTF-8 CSV file.") from None
    if not rows:
        raise MetricsError("Add at least one recipient below the CSV header.")
    return rows


def read():
    with path().open("rb") as stream:
        return parse(stream.read(MAX_BYTES + 1))


def replace(data):
    rows = parse(data)
    dest = path()
    tmp = Path(config.unique_tmp(str(dest), "import"))
    try:
        tmp.write_bytes(data)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return rows


def summarize(rows):
    return {"count": len(rows), **{
        field: sum(values[i] is not None for values in rows.values())
        for i, field in enumerate(FIELDS)
    }}


def load_exclusion_test(filters):
    """Return an O(1) membership check with no further disk or network reads."""
    validate(filters)
    if not enabled(filters):
        return None
    try:
        rows = read()
    except OSError:
        raise MetricsError("Import a recipient CSV in Settings > Sender or clear the limits.") from None
    keep_unknown = filters.get("include_unknown_recipients", False)
    bounds = []
    for i, field in enumerate(FIELDS):
        low, high = filters.get("min_" + field), filters.get("max_" + field)
        if low is None and high is None:
            continue
        if not any(values[i] is not None for values in rows.values()):
            raise MetricsError(f"The recipient CSV has no {field.replace('_', ' ')} data.")
        bounds.append((i, low if low is not None else 0, high if high is not None else MAX_INTEGER))

    def matches(values):
        return all(keep_unknown if values[i] is None else low <= values[i] <= high
                   for i, low, high in bounds)

    # Store only exceptions to the default for an unlisted ID.
    exceptions = {uid for uid, values in rows.items() if matches(values) != keep_unknown}
    return lambda uid: (str(uid) in exceptions) == keep_unknown
