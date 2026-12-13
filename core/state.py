r'''Versioned local state stores for the Unified App.

All persistent app state lives under <data_dir> as JSON files:
- sent_trades.json   trade history (behavior-parity port of Trade Bot Main.py)
- trade_groups.json  named trade groups, schema {"schema_version": 1, "groups": [...]}
- queue.json         wizard queue entries awaiting send
- exclusions.json    CCID exclusions persisted across CCID-gate visits

sent_trades.json keeps the ORIGINAL save semantics (direct write, 3 retries on
PermissionError) because the executor must behave exactly like today's bot.
The newer stores use atomic tmp+os.replace writes instead.
'''

import json
import os
import threading
import time

from .config import data_dir, unique_tmp
from .naming import legacy_history_name, parse_trade_group, strip_source_suffix

SENT_TRADES_FILE = "sent_trades.json"
TRADE_GROUPS_FILE = "trade_groups.json"
TRADE_LOG_FILE = "trade_log.json"
TRADE_LOG_WINDOW = 24 * 3600  # Roblox 24h rolling trade cap window

_SCHEMA_VERSION = 1

# Injected by webui._build_context (dual_log) so state messages - save
# confirmations, corruption warnings - reach the UI log, not just app.log.
log_fn = print


def _log(msg):
    log_fn(msg)


def store_path(filename):
    return os.path.join(data_dir(), filename)


def history_view(entry):
    """Interpret a stored history record without changing its raw shape."""
    if isinstance(entry, dict):
        return {"kind": "structured", "fingerprint": entry.get("f"),
                "group": entry.get("g"), "legacy_name": None,
                "is_skipped": entry.get("k") == "skipped", "is_excluded": False}
    text = str(entry)
    skipped = text.endswith(":SKIPPED")
    without_skip = text[:-len(":SKIPPED")] if skipped else text
    return {
        "kind": "legacy_name" if isinstance(entry, str) else "opaque",
        "fingerprint": None,
        "group": parse_trade_group(without_skip)[0],
        "legacy_name": legacy_history_name(text) if isinstance(entry, str) else None,
        "is_skipped": skipped,
        "is_excluded": isinstance(entry, str) and entry == "*",
    }


def history_matches(view, current_name, fingerprint):
    if view["kind"] == "structured":
        return view["fingerprint"] == fingerprint
    return (view["kind"] == "legacy_name"
            and view["legacy_name"] == strip_source_suffix(current_name))


# ---------------------------------------------------------------------------
# sent_trades.json - parity port of Trade Bot Main.py load/save
# ---------------------------------------------------------------------------

def load_sent_trades(path=None):
    path = path or store_path(SENT_TRADES_FILE)
    if not os.path.exists(path):
        _log("Starting with empty trade history")
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            _log("Warning: sent_trades.json has unexpected format, starting fresh")
            return {}
        return data
    except json.JSONDecodeError as e:
        bak = path + ".bak"
        if os.path.exists(bak):
            try:
                with open(bak, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    _log(f"Warning: sent_trades.json corrupted ({e}); "
                         f"recovered {sum(len(v) for v in data.values())} "
                         f"entries from backup")
                    return data
            except (OSError, json.JSONDecodeError) as e2:
                _log(f"Warning: sent_trades.json.bak also unreadable ({e2})")
        _log(f"Warning: could not parse sent_trades.json ({e}), starting fresh")
        return {}


def save_sent_trades(sent_trades, path=None):
    path = path or store_path(SENT_TRADES_FILE)
    for attempt in range(3):
        try:
            tmp = unique_tmp(path, "state")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(sent_trades, f, indent=2)
            os.replace(tmp, path)
            # .bak = byte-copy of the last successfully saved state, so a
            # later external corruption of the main file is recoverable
            try:
                with open(path + ".bak", "w", encoding="utf-8") as f:
                    f.write(json.dumps(sent_trades, indent=2))
            except OSError:
                pass
            total = sum(len(v) for v in sent_trades.values())
            _log(f"Successfully saved {total} trades across {len(sent_trades)} users")
            return True
        except PermissionError:
            if attempt < 2:
                time.sleep(0.5)
    _log("Warning: failed to save sent_trades.json after 3 attempts")
    return False


# ---------------------------------------------------------------------------
# Versioned stores (atomic writes)
# ---------------------------------------------------------------------------

def _read_versioned(path, key, default):
    if not os.path.exists(path):
        return {key: default}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or key not in data:
            _log(f"Warning: {os.path.basename(path)} has unexpected format, starting fresh")
            return {key: default}
        return data
    except json.JSONDecodeError as e:
        _log(f"Warning: could not parse {os.path.basename(path)} ({e}), starting fresh")
        return {key: default}


def _write_atomic(path, payload):
    tmp = unique_tmp(path, "state")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# trade_log.json - {"schema_version":1,"entries":[{time,user,group}]}
# One entry per SUCCESSFUL send, appended immediately at send time. Pruned
# ONLY at read time: entries older than the 24h window are dropped from the
# result and the file is rewritten without them. Never bulk-deleted on write.
# ---------------------------------------------------------------------------

# Bot thread appends while the Flask thread re-reads (status poll ~1/s), and
# load prunes (writes) at read time - all through one shared ".tmp" path.
# Without this lock a stale prune write drops just-sent entries (or a torn
# tmp publishes a truncated file), the 24h log undercounts, and the bot can
# overshoot Roblox's real 100/24h cap. RLock: append re-enters via load.
_trade_log_lock = threading.RLock()


def load_trade_log(path=None):
    path = path or store_path(TRADE_LOG_FILE)
    with _trade_log_lock:
        doc = _read_versioned(path, "entries", [])
        entries = [e for e in doc["entries"]
                   if isinstance(e, dict) and isinstance(e.get("time"), (int, float))]
        cutoff = time.time() - TRADE_LOG_WINDOW
        fresh = [e for e in entries if e["time"] >= cutoff]
        if len(fresh) < len(entries):
            _write_atomic(path, {"schema_version": _SCHEMA_VERSION, "entries": fresh})
        return fresh


def append_trade_log(entry, path=None):
    path = path or store_path(TRADE_LOG_FILE)
    with _trade_log_lock:
        entries = load_trade_log(path)  # read-time prune happens here
        entries.append(entry)
        _write_atomic(path, {"schema_version": _SCHEMA_VERSION, "entries": entries})


# ---------------------------------------------------------------------------
# trade_groups.json - {"schema_version":1,"groups":[{name,offer[],require[],importance}]}
# ---------------------------------------------------------------------------

def load_trade_groups(path=None):
    doc = _read_versioned(path or store_path(TRADE_GROUPS_FILE), "groups", [])
    return doc["groups"]


def save_trade_groups(groups, path=None):
    path = path or store_path(TRADE_GROUPS_FILE)
    _write_atomic(path, {"schema_version": _SCHEMA_VERSION, "groups": list(groups)})


# ---------------------------------------------------------------------------
# staged trades - in-memory ONLY (the wizard stages review results for the
# sender). Optional workspace recovery holds a review copy on disk; it only
# repopulates this queue after an explicit startup restore.
# ---------------------------------------------------------------------------

_queue = []
_queue_contributions = []
_queue_revision = 0
_queue_lock = threading.RLock()


def load_queue():
    with _queue_lock:
        if _queue_contributions:
            from .trade_recipes import visible_entries
            return visible_entries(list(_queue_contributions))
        return list(_queue)


def save_queue(entries):
    global _queue, _queue_contributions, _queue_revision
    with _queue_lock:
        _queue = list(entries)
        _queue_contributions = []
        _queue_revision += 1


def queue_snapshot():
    with _queue_lock:
        from .trade_recipes import visible_entries
        contributions = list(_queue_contributions)
        return {"queue": visible_entries(contributions) if contributions else list(_queue),
                "contributions": contributions, "revision": _queue_revision}


def replace_queue_contributions(entries, expected_revision=None):
    global _queue, _queue_contributions, _queue_revision
    from .trade_recipes import recipe_key, visible_entries
    candidate = list(entries)
    for entry in candidate:
        recipe_key(entry)
    visible = visible_entries(candidate)
    with _queue_lock:
        if expected_revision is not None and expected_revision != _queue_revision:
            return None
        _queue_contributions = candidate
        _queue = visible
        _queue_revision += 1
        return {"queue": list(visible), "contributions": list(candidate),
                "revision": _queue_revision}


# ---------------------------------------------------------------------------
# session exclusions - in-memory ONLY (die with the process, never persisted).
# Four independent sets:
#   session_upgrade_ccids - copies excluded from UPGRADE generation
#   session_hard_ccids    - copies hard-blacklisted from being OFFERED at all
#   session_hold_included - on-hold copies explicitly re-included by un-Xing
#   session_upgrade_hold_included - held copies re-included for UPGRADES only
# (replaces the old persisted exclusions.json store)
# ---------------------------------------------------------------------------

session_upgrade_ccids: set = set()
session_hard_ccids: set = set()
session_hold_included: set = set()
session_upgrade_hold_included: set = set()


def toggle_session_ccid(scope, ccid, excluded):
    """scope: 'upgrade' | 'hard'. Returns the updated set."""
    target = session_upgrade_ccids if scope == "upgrade" else session_hard_ccids
    if excluded:
        target.add(str(ccid))
    else:
        target.discard(str(ccid))
    return target


def clear_session_exclusions():
    session_upgrade_ccids.clear()
    session_hard_ccids.clear()
    session_hold_included.clear()
    session_upgrade_hold_included.clear()
