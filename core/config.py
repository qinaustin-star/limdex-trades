r"""Unified configuration: schema, first-run migration, loading.

Migration reads the two legacy configs READ-ONLY and never mutates them.
Sources (when running from source tree):
  <root>\Trade Bot\config.json                                (nested)
  <root>\Trade Maker\Trade Makers\Upgrade Maker\upgrade_config.json  (flat)
When frozen (exe), sources are absent -> defaults are written instead.
"""
import json
import os
import sys

_SCHEMA_VERSION = 1

# Real .ROBLOSECURITY values are _|WARNING-prefixed and ~1200 chars; the
# floor below is deliberately generous so a truncated/rotated value can
# never overwrite a good cookie while real ones always pass.
_COOKIE_MIN_LEN = 500


def looks_like_jwt(token):
    """3 dot-separated parts (real _RoliVerification shape)."""
    parts = str(token).split(".")
    return len(parts) == 3 and all(p for p in parts)


def sane_player_id(value):
    """Player id as int, or None. Rejects tiny/zero values no real account
    has had for ~15 years, so junk can never overwrite a good id."""
    try:
        pid = int(value)
    except (TypeError, ValueError):
        return None
    return pid if pid >= 1000 else None


def looks_like_cookie(value):
    """True only for a plausible .ROBLOSECURITY value."""
    s = value.strip() if isinstance(value, str) else ""
    return s.startswith("_|WARNING") and len(s) >= _COOKIE_MIN_LEN


def unique_tmp(path, tag):
    """Process-unique temp path. The host process and the webui both write
    config.json; sharing one bare `.tmp` lets a concurrent write publish a
    partial file (or PermissionError on Windows). Same-process threads are
    already serialized by locks, so pid suffices."""
    return "%s.%s-%d.tmp" % (path, tag, os.getpid())

_DEFAULTS = {
    "credentials": {"roblox_cookie": "", "opt_secret": "", "roblox_cloud_api_key": ""},
    "rolimons": {"roli_data": "", "roli_verification": ""},
    "trading_limits": {"only_one_trade_per_tradegroup": True, "max_trades_sent": 80,
                       "max_trades_from_file": False},
    "delays": {
        "start_time_delay_minutes": 0,
        "between_trade_types_seconds": 1,
        "between_users_seconds": 5,
        "disable_startup_warnings": False,
    },
    "filters": {
        "exclude_top_value_count": 0,
        "min_inventory_value": None,
        "max_inventory_value": None,
        "min_trade_ads": None,
        "max_trade_ads": None,
        "include_unknown_recipients": False,
        "owned_since_min_days": 2,
        "owned_since_max_days": 90,
        "last_online_max_days": 14,
    },
    "drop_detection": {
        "enabled": True,
        "drop_whitelist": [],
        "max_value_threshold": 100000,
        "price_ranges": {"0-5000": 50, "5001-20000": 100, "20001-100000": 200},
    },
    "routility_drop_detection": {
        "enabled": False,
        "drop_whitelist": [],
        "max_value_threshold": 100000,
        "price_ranges": {"0-5000": 50, "5001-20000": 100, "20001-100000": 200},
    },
    "pricing": {
        "display_value_basis": "rolimons_value",
        "robux_conversion": {"enabled": True, "usd_per_1000": "3"},
        "basis_inputs": {"routility_usd": {"usd_options": {
            "include_valued": False, "include_unvalued": False}}},
    },
    "finders": {
        "combo": {
            "blacklisted_ids": [],
            "whitelisted_ids": [],
            "max_item_value": None,
            "exclude_bundles": False,
            "include_unassigned_demand": False,
        },
        "upgrade": {
            "robux": 0,
            "robux_group_amount": 10,
            "robux_tolerance_pct": 10,
            "upgrade_targets": {"3_items": "5-7%", "4_items": "6-8%"},
            "blacklisted_ids": [],
            "blacklisted_ccids": [],
            "whitelisted_ccids": [],
            "whitelisted_ids": [],
            "include_unassigned_demand": False,
            "include_on_hold": False,
            "exclude_bundles": False,
            "max_target_value": 60000,
            "prioritize_rap_over_demand": False,
            "max_item_percentage": 70,
        },
    },
    "discord": {"webhook_url": "", "bot_token": "", "channel_id": ""},
    "app": {"user_id": None},
}


def ua_root():
    """Directory of the Unified App package root (works frozen and from source)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)  # exe dir, never onefile temp
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_dir():
    d = os.path.join(ua_root(), "data")
    os.makedirs(d, exist_ok=True)
    return d


def config_path():
    return os.path.join(data_dir(), "config.json")


def _source_data_dir():
    """The source tree's <repo>\\data when this exe lives in <repo>\\dist."""
    if not getattr(sys, "frozen", False):
        return None
    exe_dir = os.path.dirname(sys.executable)
    if os.path.basename(exe_dir).lower() != "dist":
        return None
    cand = os.path.join(os.path.dirname(exe_dir), "data")
    return cand if os.path.isdir(cand) else None


def migrate_source_data():
    """Import only into a fresh dist installation, never over an existing profile."""
    from pathlib import Path
    import shutil
    import tempfile

    dst = Path(ua_root()) / "data"
    if os.path.lexists(dst):
        return
    source = _source_data_dir()
    if not source:
        return
    src = Path(source)
    if src.is_symlink() or src.is_junction():
        raise OSError("Cannot import a linked data folder.")
    # A locked file must leave both the source and the next launch recoverable.
    # A sibling stage keeps the final rename on the same Windows volume.
    with tempfile.TemporaryDirectory(dir=dst.parent, prefix=".limdex-import-") as temp:
        staged = Path(temp) / "data"
        staged.mkdir()

        def copy_folder(folder, target):
            # iterdir propagates permission failures instead of skipping files.
            for item in folder.iterdir():
                if item.is_symlink() or item.is_junction():
                    raise OSError("Cannot import linked profile files.")
                if item == src / ".migrated-from-source-2":
                    continue
                child = target / item.name
                if item.is_dir():
                    child.mkdir()
                    copy_folder(item, child)
                elif item.is_file():
                    shutil.copy2(item, child)
                else:
                    raise OSError("Cannot import an unsupported profile file.")

        copy_folder(src, staged)
        (staged / ".migrated-from-source-2").write_text("source data imported\n", encoding="utf-8")
        staged.rename(dst)


def _deep_merge(base, extra):
    out = dict(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def migrate(sources):
    """Build unified config dict from legacy source dicts (read-only inputs).

    sources: {"trade_bot": dict|None, "upgrade_maker": dict|None}
    Returns (config_dict, warnings:list[str]).
    """
    cfg = json.loads(json.dumps(_DEFAULTS))  # deep copy
    warnings = []

    tb = sources.get("trade_bot")
    if tb:
        cfg["credentials"] = _deep_merge(cfg["credentials"], tb.get("credentials", {}))
        cfg["rolimons"] = _deep_merge(cfg["rolimons"], tb.get("rolimons", {}))
        cfg["trading_limits"] = _deep_merge(cfg["trading_limits"], tb.get("trading_limits", {}))
        cfg["delays"] = _deep_merge(cfg["delays"], tb.get("delays", {}))
        cfg["filters"] = _deep_merge(cfg["filters"], tb.get("filters", {}))
        cfg["discord"]["webhook_url"] = tb.get("discord", {}).get("webhook_url", "")
    else:
        warnings.append("Trade Bot config.json not found - credentials/limits left as defaults.")

    um = sources.get("upgrade_maker")
    if um:
        up = cfg["finders"]["upgrade"]
        for key in (
            "robux", "robux_group_amount", "robux_tolerance_pct", "upgrade_targets",
            "blacklisted_ids", "blacklisted_ccids", "whitelisted_ccids", "whitelisted_ids",
            "include_unassigned_demand", "exclude_bundles", "max_target_value",
            "prioritize_rap_over_demand", "max_item_percentage",
        ):
            if key in um:
                up[key] = um[key]
        if "drop_detection" in um:
            cfg["drop_detection"] = _deep_merge(cfg["drop_detection"], um["drop_detection"])
        if um.get("user_id"):
            cfg["app"]["user_id"] = um["user_id"]
        # ROBLOSECURITY_COOKIE intentionally NOT copied: credentials.roblox_cookie
        # (from Trade Bot) is the single cookie for the whole app.
    else:
        warnings.append("Upgrade Maker upgrade_config.json not found - finder defaults used.")

    # google_sheets and sharking_mode are deliberately dropped (plan Scope OUT).
    cfg["schema_version"] = _SCHEMA_VERSION
    return cfg, warnings


def _read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def discover_sources():
    """Locate legacy configs relative to the app root (source-tree layout)."""
    root = os.path.dirname(ua_root())
    tb = os.path.join(root, "Trade Bot", "config.json")
    um = os.path.join(
        root, "Trade Maker", "Trade Makers", "Upgrade Maker", "upgrade_config.json"
    )
    sources = {"trade_bot": None, "upgrade_maker": None}
    if os.path.isfile(tb):
        sources["trade_bot"] = _read_json(tb)
    if os.path.isfile(um):
        sources["upgrade_maker"] = _read_json(um)
    return sources


class ConfigError(Exception):
    pass


def ensure_ready(force=False):
    """Create data\\config.json on first run; return loaded config dict.

    Existing files are deep-merged over defaults so NEW default keys appear
    on old installs (missing keys filled in, saved values never clobbered).
    Corrupt existing JSON raises ConfigError without writing anything.
    """
    migrate_source_data()
    path = config_path()
    if os.path.isfile(path) and not force:
        try:
            loaded = _read_json(path)
        except (ValueError, OSError) as exc:
            raise ConfigError("Cannot read data/config.json. Keep a copy and restore a valid backup.") from exc
        return _upgrade_loaded(loaded)

    cfg, warnings = migrate(discover_sources())
    tmp = unique_tmp(path, "cfg")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, path)  # atomic: no partial writes
    for w in warnings:
        print(f"[config] {w}")
    return cfg


def drop_exclusion_ids(ids, *, strict=False):
    """Normalize item IDs from old profiles and current settings edits."""
    if not isinstance(ids, list):
        if strict:
            raise ValueError("Expected a list of item IDs")
        return []
    normalized = {}
    for value in ids:
        if type(value) is int:
            item_id = value
        elif isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 16:
            item_id = int(value)
        else:
            item_id = 0
        # The embedded browser must round-trip these IDs as exact integers.
        if not 0 < item_id <= 2**53 - 1:
            if strict:
                raise ValueError("Invalid item ID")
            continue
        normalized[item_id] = None
    return list(normalized)


def _upgrade_loaded(cfg):
    """Fill in new default keys + hoist legacy drop_detection blocks."""
    if not isinstance(cfg, dict) or any(
            key in cfg and not isinstance(cfg[key], dict) for key in _DEFAULTS):
        raise ConfigError("Invalid settings in data/config.json. Keep a copy and restore a valid backup.")
    base = _DEFAULTS
    legacy = (
        cfg.get("finders", {}).get("combo", {}).get("drop_detection")
        or cfg.get("finders", {}).get("upgrade", {}).get("drop_detection")
    )
    if legacy and not isinstance(cfg.get("drop_detection"), dict):
        # old install: finder-level block becomes the shared root default
        base = json.loads(json.dumps(_DEFAULTS))
        base["drop_detection"] = _deep_merge(_DEFAULTS["drop_detection"], legacy)
    upgraded = _deep_merge(base, cfg)
    upgraded["finders"] = dict(upgraded["finders"])
    for mode in ("upgrade", "combo"):
        finder = dict(upgraded["finders"][mode])
        for key in ("blacklisted_ids", "whitelisted_ids"):
            finder[key] = drop_exclusion_ids(finder.get(key))
        upgraded["finders"][mode] = finder
    # Range maps are user-owned collections, not defaults to resurrect on reload.
    for section in ("drop_detection", "routility_drop_detection"):
        saved = cfg.get(section, {})
        upgraded[section] = dict(upgraded[section])
        upgraded[section]["drop_whitelist"] = drop_exclusion_ids(upgraded[section].get("drop_whitelist"))
        ranges = saved.get("price_ranges", upgraded[section]["price_ranges"])
        if isinstance(ranges, dict):
            upgraded[section]["price_ranges"] = dict(ranges)
    return upgraded


def save_config(cfg):
    """Persist edits back to data\\config.json atomically."""
    cfg["schema_version"] = _SCHEMA_VERSION
    path = config_path()
    tmp = unique_tmp(path, "webui")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, path)
