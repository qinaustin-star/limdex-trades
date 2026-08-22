#!/usr/bin/env python3
"""Chrome Native Messaging host for Unified App credential sync.

Chrome launches this script (via run_host.bat) and writes length-prefixed
JSON messages on stdin: 4-byte little-endian u32 length + UTF-8 JSON body.
Each message carries {roblox_cookie, user_id, roli_data, roli_verification};
we merge them into the app's config.json using the SAME rules as the webui
/api/credentials-sync endpoint: only non-empty values are written, and
opt_secret / roblox_cloud_api_key are never touched.

The running exe reads config only at startup -> restart-to-apply.
Stdlib only; exits when stdin closes.
"""

import json
import os
import struct
import sys

HOST_DIR = os.path.dirname(os.path.abspath(__file__))
UA_ROOT = os.path.dirname(HOST_DIR)


def config_path():
    """Prefer the packaged exe's live config, fall back to source-tree config."""
    dist_cfg = os.path.join(UA_ROOT, "dist", "data", "config.json")
    if os.path.isfile(dist_cfg):
        return dist_cfg
    return os.path.join(UA_ROOT, "data", "config.json")


def _non_empty(value):
    return isinstance(value, str) and value.strip() != ""


def merge_credentials(cfg, msg):
    """Apply sync-message fields into cfg. Returns list of updated field names."""
    updated = []
    creds = cfg.setdefault("credentials", {})
    roli = cfg.setdefault("rolimons", {})
    app = cfg.setdefault("app", {})

    cookie = msg.get("roblox_cookie")
    if _non_empty(cookie):
        creds["roblox_cookie"] = cookie.strip()
        updated.append("roblox_cookie")

    roli_data = msg.get("roli_data")
    if _non_empty(roli_data):
        roli["roli_data"] = roli_data.strip()
        updated.append("roli_data")

    roli_verif = msg.get("roli_verification")
    if _non_empty(roli_verif):
        roli["roli_verification"] = roli_verif.strip()
        updated.append("roli_verification")

    try:
        user_id_int = int(msg.get("user_id"))
    except (TypeError, ValueError):
        user_id_int = None
    if user_id_int is not None:
        app["user_id"] = user_id_int
        updated.append("user_id")

    return updated


def handle_message(raw):
    """Merge one raw stdin frame into config.json. Returns reply dict."""
    try:
        msg = json.loads(raw.decode("utf-8"))
        if not isinstance(msg, dict):
            raise ValueError("message must be a JSON object")
    except (UnicodeDecodeError, ValueError) as exc:
        return {"ok": False, "error": "bad message: %s" % exc}

    path = config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cfg = {}
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                cfg = json.load(fh)
            if not isinstance(cfg, dict):
                return {"ok": False, "error": "config root is not an object"}
        except ValueError as exc:
            return {"ok": False, "error": "config unreadable: %s" % exc}

    updated = merge_credentials(cfg, msg)

    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
    os.replace(tmp, path)

    return {"ok": True, "updated": updated}


def read_message():
    """Read one length-prefixed frame. None when stdin closes."""
    raw_len = sys.stdin.buffer.read(4)
    if len(raw_len) < 4:
        return None
    (length,) = struct.unpack("<I", raw_len)
    if length == 0:
        return b""
    return sys.stdin.buffer.read(length)


def send_message(payload):
    encoded = json.dumps(payload).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(encoded)))
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()


def main():
    while True:
        raw = read_message()
        if raw is None:
            break
        try:
            reply = handle_message(raw)
        except Exception as exc:  # never crash Chrome's pipe
            reply = {"ok": False, "error": repr(exc)}
        send_message(reply)


if __name__ == "__main__":
    main()
