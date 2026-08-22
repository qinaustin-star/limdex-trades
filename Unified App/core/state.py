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
import time

from .config import data_dir

SENT_TRADES_FILE = "sent_trades.json"
TRADE_GROUPS_FILE = "trade_groups.json"
QUEUE_FILE = "queue.json"
EXCLUSIONS_FILE = "exclusions.json"

_SCHEMA_VERSION = 1


def store_path(filename):
    return os.path.join(data_dir(), filename)


# ---------------------------------------------------------------------------
# sent_trades.json - parity port of Trade Bot Main.py load/save
# ---------------------------------------------------------------------------

def load_sent_trades(path=None):
    path = path or store_path(SENT_TRADES_FILE)
    if not os.path.exists(path):
        print("Starting with empty trade history")
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            print("Warning: sent_trades.json has unexpected format, starting fresh")
            return {}
        return data
    except json.JSONDecodeError as e:
        print(f"Warning: could not parse sent_trades.json ({e}), starting fresh")
        return {}


def save_sent_trades(sent_trades, path=None):
    path = path or store_path(SENT_TRADES_FILE)
    for attempt in range(3):
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(sent_trades, f, indent=2)
            total = sum(len(v) for v in sent_trades.values())
            print(f"Successfully saved {total} trades across {len(sent_trades)} users")
            return True
        except PermissionError:
            if attempt < 2:
                time.sleep(0.5)
    print("Warning: failed to save sent_trades.json after 3 attempts")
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
            print(f"Warning: {os.path.basename(path)} has unexpected format, starting fresh")
            return {key: default}
        return data
    except json.JSONDecodeError as e:
        print(f"Warning: could not parse {os.path.basename(path)} ({e}), starting fresh")
        return {key: default}


def _write_atomic(path, payload):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp, path)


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
# queue.json - {"schema_version":1,"queue":[...]}
# ---------------------------------------------------------------------------

def load_queue(path=None):
    doc = _read_versioned(path or store_path(QUEUE_FILE), "queue", [])
    return doc["queue"]


def save_queue(entries, path=None):
    path = path or store_path(QUEUE_FILE)
    _write_atomic(path, {"schema_version": _SCHEMA_VERSION, "queue": list(entries)})


# ---------------------------------------------------------------------------
# exclusions.json - {"schema_version":1,"excluded_ccids":[...]}
# ---------------------------------------------------------------------------

def load_exclusions(path=None):
    doc = _read_versioned(path or store_path(EXCLUSIONS_FILE), "excluded_ccids", [])
    return set(doc["excluded_ccids"])


def save_exclusions(excluded, path=None):
    path = path or store_path(EXCLUSIONS_FILE)
    _write_atomic(path, {"schema_version": _SCHEMA_VERSION,
                         "excluded_ccids": sorted(excluded)})


def add_exclusion(ccid, path=None):
    excluded = load_exclusions(path)
    excluded.add(str(ccid))
    save_exclusions(excluded, path)
    return excluded


def remove_exclusion(ccid, path=None):
    excluded = load_exclusions(path)
    excluded.discard(str(ccid))
    save_exclusions(excluded, path)
    return excluded
