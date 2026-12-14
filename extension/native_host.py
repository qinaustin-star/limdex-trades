#!/usr/bin/env python3
r"""Chrome Native Messaging host for Unified App credential sync.

Chrome launches this script (via run_host.bat) and writes length-prefixed
JSON messages on stdin: 4-byte little-endian u32 length + UTF-8 JSON body.
Each message carries {roblox_cookie, user_id, roli_data, roli_verification,
adurite_cookies}; we merge them into the app's config.json using the SAME
rules as the webui /api/credentials-sync endpoint: only non-empty values are
written, and opt_secret / roblox_cloud_api_key are never touched.

The frozen exe reads dist\data\config.json while source runs read the tree
config - when both exist we merge into BOTH so either launch mode stays fresh.
When the sibling Rolimons App config exists, we also refresh its poster
credentials (roli_verification + player_id) and its adurite cookie jar from
the same sync message.
Stdlib only; exits when stdin closes.
"""

import json
import os
import re
import struct
import sys

HOST_DIR = os.path.dirname(os.path.abspath(__file__))
UA_ROOT = os.path.dirname(HOST_DIR)
SERVICE_FIELDS = {
    "roblox": {"roblox_cookie", "user_id"},
    "rolimons": {"roli_data", "roli_verification"},
    "routility": {"routility_cookies"},
    "adurite": {"adurite_cookies"},
}


def scoped_message(msg):
    """New extension messages carry an explicit selection; old host clients remain compatible."""
    if "services" not in msg:
        return msg, None
    chosen = msg["services"]
    if not isinstance(chosen, list) or any(not isinstance(key, str) or key not in SERVICE_FIELDS for key in chosen):
        raise ValueError("invalid service selection")
    allowed = set().union(*(SERVICE_FIELDS[key] for key in chosen)) if chosen else set()
    return {key: value for key, value in msg.items() if key in allowed}, set(chosen)


def write_json(path, value):
    tmp = "%s.host-%d.tmp" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(value, fh, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def config_paths():
    """Every live config target. dist preferred when present; source kept in
    sync too when it exists (source runs resolve data_dir() to the tree)."""
    dist_cfg = os.path.join(UA_ROOT, "dist", "data", "config.json")
    src_cfg = os.path.join(UA_ROOT, "data", "config.json")
    targets = []
    if os.path.isfile(dist_cfg):
        targets.append(dist_cfg)
    if os.path.isfile(src_cfg):
        targets.append(src_cfg)
    return targets or [src_cfg]  # fresh install: create in the source tree


def rolimons_app_root():
    """Sibling Rolimons App project dir, whether or not it is installed.

    Walks up from the app looking for a sibling Rolimons Ecosystem folder
    so folder renames/moves don't break the credential sync."""
    d = UA_ROOT
    for _ in range(6):
        cand = os.path.join(os.path.dirname(d), "Rolimons Ecosystem")
        if os.path.isdir(cand):
            return cand
        d = os.path.dirname(d)
    return os.path.join(os.path.dirname(os.path.dirname(UA_ROOT)), "Rolimons Ecosystem")


def rolimons_app_config():
    """Sibling Rolimons App config path, if that project is installed."""
    return os.path.join(rolimons_app_root(), "data", "config.json")


def rolimons_poster_paths():
    """Every live Rolimons App config target - mirrors config_paths().

    The frozen exe reads dist\\data\\config.json while source runs read the
    tree config; when both exist we merge into BOTH so either launch mode
    stays fresh. Only existing installs are touched."""
    root = rolimons_app_root()
    targets = []
    for path in (os.path.join(root, "dist", "data", "config.json"),
                 os.path.join(root, "data", "config.json")):
        if os.path.isfile(path):
            targets.append(path)
    return targets


def _non_empty(value):
    return isinstance(value, str) and value.strip() != ""


def _looks_like_jwt(token):
    """Belt-and-suspenders shape check so a degraded sync message can never
    clobber a good _RoliVerification (real ones are 3 dot-separated parts)."""
    parts = str(token).split(".")
    return len(parts) == 3 and all(p for p in parts)


def _sane_player_id(value):
    """Player id as int, or None. Rejects tiny/zero values no real account
    has had for ~15 years, so junk can never overwrite a good id."""
    try:
        pid = int(value)
    except (TypeError, ValueError):
        return None
    return pid if pid >= 1000 else None


def _looks_like_cookie(value):
    """True only for a plausible .ROBLOSECURITY value (real ones are
    _|WARNING-prefixed and ~1200 chars; floor is deliberately generous).
    Mirrors core/config.py: kept stdlib-local because the host runs standalone."""
    s = value.strip() if isinstance(value, str) else ""
    return s.startswith("_|WARNING") and len(s) >= 500


def merge_credentials(cfg, msg):
    """Apply sync-message fields into cfg. Returns list of updated field names."""
    updated = []
    creds = cfg.setdefault("credentials", {})
    roli = cfg.setdefault("rolimons", {})
    app = cfg.setdefault("app", {})

    cookie = msg.get("roblox_cookie")
    if _looks_like_cookie(cookie):
        creds["roblox_cookie"] = cookie.strip()
        updated.append("roblox_cookie")

    roli_data = msg.get("roli_data")
    if _non_empty(roli_data):
        roli["roli_data"] = roli_data.strip()
        updated.append("roli_data")

    roli_verif = msg.get("roli_verification")
    if _non_empty(roli_verif) and _looks_like_jwt(roli_verif.strip()):
        roli["roli_verification"] = roli_verif.strip()
        updated.append("roli_verification")

    user_id_int = _sane_player_id(msg.get("user_id"))
    if user_id_int is not None:
        app["user_id"] = user_id_int
        updated.append("user_id")

    return updated


def merge_rolimons_poster(cfg, msg):
    """Apply sync-message identity + adurite cookies into the Rolimons App config."""
    updated = []
    poster = cfg.setdefault("poster", {})

    roli_verif = msg.get("roli_verification")
    if _non_empty(roli_verif) and _looks_like_jwt(roli_verif.strip()):
        poster["roli_verification"] = roli_verif.strip()
        updated.append("poster.roli_verification")

    user_id_int = _sane_player_id(msg.get("user_id"))
    if user_id_int is not None:
        poster["player_id"] = user_id_int
        updated.append("poster.player_id")

    cookie = msg.get("roblox_cookie")
    if _looks_like_cookie(cookie):
        poster["roblox_cookie"] = cookie.strip()
        updated.append("poster.roblox_cookie")

    jar = msg.get("adurite_cookies")
    if isinstance(jar, dict) and jar:
        cookies = cfg.setdefault("adurite", {}).setdefault("cookies", {})
        wrote = False
        for name, value in jar.items():
            if _non_empty(value):
                cookies[str(name)] = value.strip()
                wrote = True
        if wrote:
            updated.append("adurite.cookies")

    return updated


def handle_message(raw):
    """Merge one raw stdin frame into every existing config location."""
    try:
        msg = json.loads(raw.decode("utf-8"))
        if not isinstance(msg, dict):
            raise ValueError("message must be a JSON object")
        msg, chosen = scoped_message(msg)
    except (UnicodeDecodeError, ValueError) as exc:
        return {"ok": False, "error": "bad message: %s" % exc}

    errors = []
    updated = set()
    written = 0
    trade_bot_paths = config_paths() if chosen is None or chosen & {"roblox", "rolimons"} else []
    poster_paths = rolimons_poster_paths() if chosen is None or chosen else []
    for path in trade_bot_paths:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            cfg = {}
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as fh:
                    cfg = json.load(fh)
                if not isinstance(cfg, dict):
                    raise ValueError("config root is not an object")
        except (ValueError, OSError) as exc:
            # One locked/corrupt target must not abort the remaining ones.
            errors.append("%s: %s" % (path, exc))
            continue
        changes = merge_credentials(cfg, msg)
        if changes:
            try:
                write_json(path, cfg)
            except OSError as exc:
                errors.append("%s: %s" % (path, exc))
                continue
            updated.update(changes)
            written += 1

    for path in poster_paths:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as fh:
                cfg = json.load(fh)
            if not isinstance(cfg, dict):
                raise ValueError("config root is not an object")
        except (ValueError, OSError) as exc:
            errors.append("%s: %s" % (path, exc))
            continue
        changes = merge_rolimons_poster(cfg, msg)
        if changes:
            try:
                write_json(path, cfg)
            except OSError as exc:
                errors.append("%s: %s" % (path, exc))
                continue
            updated.update(changes)
            written += 1
        jar = msg.get("routility_cookies")
        if isinstance(jar, dict) and len(jar) <= 20 and all(
            re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", name)
            and isinstance(value, str)
            and re.fullmatch(r"[!-:<-~]{1,4096}", value)
            for name, value in jar.items()
        ):
            session_path = os.path.join(os.path.dirname(path), "routility-session.json")
            try:
                write_json(session_path, jar)
            except OSError as exc:
                errors.append("%s: %s" % (session_path, exc))
                continue
            written += 1
            updated.add("poster.routility_session")

    if errors and not written:
        return {"ok": False, "error": errors[0]}
    return {"ok": True, "updated": sorted(updated), "files": written, "partial": bool(errors)}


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
