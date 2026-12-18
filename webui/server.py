"""WebUI server for Unified App - Flask routes behind the pywebview window.

Route groups mirror the wizard steps:
  config | gate (CCID exclusion) | combo/upgrade generation |
  trade-group CRUD | queue CRUD | send control + log tail.
"""
import json
import hashlib
import os
import re
import glob
import time
import threading
from copy import deepcopy
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation

from flask import Flask, g, jsonify, request, render_template, Response, make_response, send_file

from core import config as core_config
from core import recipient_metrics, state
from core import workspace
from gate import ccid_gate
from finders import combo_finder, drop_detection, upgrade_finder
from core.naming import down_name, up_name, source_name, preferred_acronym
from core.trade_recipes import SOURCE_PRIORITY
from core.trade_comparisons import compare_entries, validate_entries
from core import imgcache
from core.routility import RoutilityData, RoutilityUnavailable
from core.top_value_exclusions import valid_count
from core.pricing import (BASES, basis_amount, make_snapshot, money,
                          normalize_usd_options, usd_available, usd_eligible, wire)
from core.item_badges import build_badge_map
from executor.trade_bot import TradeBotService

_lock = threading.Lock()
# Guards _last_gate_instances: gate_fetch rebuilds it while upgrade_generate,
# gate_toggle and the export read it on other Flask threads.
_gate_lock = threading.Lock()
_routility_lock = threading.Lock()
_routility = None
_CATALOG_NOT_PASSED = object()
_DETAILS_NOT_PASSED = object()


def _item_badge_snapshot(ctx, catalog=_CATALOG_NOT_PASSED,
                         rolimons_details=_DETAILS_NOT_PASSED):
    client = ctx["client"]
    if rolimons_details is _DETAILS_NOT_PASSED:
        details = (getattr(client, "rolimons_item_values", None)
                   or getattr(client, "_details_cache", (None, {}))[1] or {})
    else:
        details = rolimons_details or {}
    details_cache = getattr(client, "_details_cache", None)
    details_at = details_cache[0] if isinstance(details_cache, tuple) and details_cache else None
    routility_available = False
    if catalog is _CATALOG_NOT_PASSED:
        try:
            catalog = _routility_service().catalog()
        except RoutilityUnavailable:
            catalog = None
    if catalog:
        routility_available = True
        items = catalog.get("items", {})
        fetched_at, stale = catalog.get("fetched_at"), bool(catalog.get("stale"))
    else:
        items, fetched_at, stale = {}, None, False
    return {
        "items": build_badge_map(details, items),
        "rolimons_at": details_at,
        "routility_at": fetched_at,
        "routility_stale": stale,
        "routility_available": routility_available,
    }


def _routility_service():
    global _routility
    with _routility_lock:
        if _routility is None:
            _routility = RoutilityData()
        return _routility


def _queue_to_groups(entries, pricing_context=None):
    """Bridge wizard queue -> executor trade groups (name|offer|require schema).

    downgrade: offer = the anchor copy, require = the received combo pieces.
    upgrade:   offer = given items (+ robux), require = the upgraded-to item.
    custom:    payload carries offer/require/offer_robux directly (popup-built).
    Duplicate combo ids are folded into quantities via Counter.
    """
    groups = []
    used_names = set()
    for unique_number, e in enumerate(entries or [], 1):
        if not isinstance(e, dict):
            continue
        name = str(e.get("group_name") or "trade")
        before_count = len(groups)
        generation = e.get("generation")
        basis = generation.get("basis") if isinstance(generation, dict) else None
        if basis in SOURCE_PRIORITY:
            name = source_name(name, basis, unique_number)
        p = e.get("payload")
        path = e.get("path")
        try:
            if path == "downgrade":
                anchor = str(int(p["anchor_asset_id"]))
                groups.append({
                    "name": name,
                    "offer": {anchor: 1},
                    "require": {str(int(i)): n for i, n in Counter(p["item_ids"]).items()},
                    "offer_robux": 0,
                    "require_robux": 0,
                })
            elif path == "upgrade":
                groups.append({
                    "name": name,
                    "offer": {str(int(i)): n for i, n in Counter(p["give_ids"]).items()},
                    "require": {str(int(p["get_id"])): 1},
                    "offer_robux": int(p.get("robux_added") or 0),
                    "require_robux": 0,
                })
            elif path == "custom":
                def _qty_map(side):
                    if isinstance(side, dict):
                        return {str(int(k)): int(v) for k, v in side.items()}
                    return {str(int(i)): n for i, n in Counter(side).items()}
                groups.append({
                    "name": name,
                    "offer": _qty_map(p["offer"]),
                    "require": _qty_map(p["require"]),
                    "offer_robux": int(p.get("offer_robux") or 0),
                    "require_robux": int(p.get("require_robux") or 0),
                })
            if len(groups) > before_count:
                if name in used_names:
                    groups.pop()
                    raise ValueError("duplicate execution name")
                used_names.add(name)
                if pricing_context is not None:
                    pricing_context[name] = {"generation": deepcopy(generation) if isinstance(generation,dict) else {},
                                             "preview_path": path, "preview_review": deepcopy(e.get("review")),
                                             "preview_items": deepcopy(e.get("reviewItems") or {})}
        except (KeyError, TypeError, ValueError) as e:
            _log_line(f"[send] skipping malformed queue entry '{name}': {e}")
    return groups
_ctx = {}  # {"client": RobloxClient, "cfg": dict, "bot": TradeBotService}
_ctx_lock = threading.Lock()  # rebuilds are not atomic; warmup must not race a request
_last_gate_instances = []  # last /api/gate fetch, for resolving ccids -> names in the export


class _LogBuffer:
    """Bounded UI log with stable absolute line indices.

    Trimming drops the OLDEST half once MAX is hit; `base` tracks how many
    lines were dropped so __len__ stays the absolute index of the next line -
    failed-row `log_line` jumps and /api/log?start= keep pointing at the right
    absolute position even after a trim."""

    MAX = 20000

    def __init__(self):
        self._lines = []
        self.base = 0  # absolute index of self._lines[0]

    def append(self, msg):
        self._lines.append(str(msg))
        if len(self._lines) > self.MAX:
            drop = self.MAX // 2
            del self._lines[:drop]
            self.base += drop

    def __len__(self):
        return self.base + len(self._lines)

    def __iter__(self):
        return iter(self._lines)

    def tail(self, n):
        return self._lines[-n:] if n > 0 else []

    def from_index(self, start):
        """(lines_from_absolute_start, actual_start) - clamps into range."""
        i = min(max(0, start - self.base), len(self._lines))
        return self._lines[i:], self.base + i


def _log_line(msg):
    """Server-side event line: UI log buffer + stdout (tees into app.log)."""
    buf = _ctx.get("log")
    if buf is not None:
        buf.append(msg)
    try:
        print(msg)
    except Exception:
        pass


def _gate_snapshot():
    """Thread-safe copy of the last gate fetch (never iterate the live list)."""
    with _gate_lock:
        return list(_last_gate_instances)


def _cred_sig(cfg):
    """Credential fingerprint - rebuild the client when any of these change on disk."""
    cred, roli = cfg["credentials"], cfg["rolimons"]
    return (cred["roblox_cookie"], cred["opt_secret"], cred["roblox_cloud_api_key"],
            roli["roli_data"], roli["roli_verification"])


def _build_context(force=False):
    with _ctx_lock:
        return _build_context_locked(force)


def _build_context_locked(force=False):
    """Lazily construct client + bot service from the unified config.

    Re-reads config.json on every call; when the credential values changed
    (e.g. the extension pushed a rotated cookie) the client is rebuilt unless
    a send is currently running - no more restart-to-apply."""
    cfg = core_config.ensure_ready()
    sig = _cred_sig(cfg)
    if _ctx:
        if _ctx.get("sig") == sig and not force:
            return _ctx
        # A rebuild while a send runs orphans the live bot thread (status/log
        # then follow a fresh idle bot: unstoppable, and Start would launch a
        # second concurrent send). Defer instead - applies to force=True too.
        status = _ctx["bot"].status()
        if isinstance(status, dict) and status.get("running"):
            if not _ctx.get("_warned_swap"):
                _log_line("[server] credentials changed on disk but a send is running; "
                          "new cookie applies after it stops")
                _ctx["_warned_swap"] = True
            return _ctx
        # idle -> fall through and rebuild with fresh credentials
    # the log buffer survives rebuilds: a rotated-cookie swap must not wipe
    # the visible history (and threads from the old context still write to it)
    log_lines = _ctx.get("log")
    if log_lines is None:
        log_lines = _LogBuffer()
    elif _ctx:
        _log_line("[server] credentials changed - client rebuilt with new settings")

    def dual_log(msg):
        s = str(msg)
        log_lines.append(s)
        try:
            print(s)
        except Exception:
            pass

    from core.roblox_api import RobloxClient
    cred = cfg["credentials"]
    roli = cfg["rolimons"]
    try:
        client = RobloxClient(
            roblox_cookie=cred["roblox_cookie"],
            opt_secret=cred["opt_secret"],
            cloud_api_key=cred["roblox_cloud_api_key"],
            rolimons_roli_data=roli["roli_data"],
            rolimons_roli_verification=roli["roli_verification"],
        )
    except Exception as e:
        _log_line(f"[server] client build failed: {e}")
        raise
    # state.py's own messages (save confirmations, corruption warnings) and
    # the finders' output join the same stream instead of printing to
    # app.log only
    state.log_fn = dual_log
    drop_detection.log = dual_log
    upgrade_finder.log = dual_log
    bot = TradeBotService(client, cfg, log_fn=dual_log)
    bot.log_ref = log_lines  # lets failed rows reference the log line index
    client.log_fn = dual_log  # roblox_api lines join the same stream
    park = getattr(bot, "park_copies", None)
    if park is not None:
        client.park_cb = park  # 2a: park our ccids from failed trades
    _ctx.clear()
    _ctx.update({"client": client, "cfg": cfg, "bot": bot, "log": log_lines,
                 "sig": sig, "_warned_swap": False})
    return _ctx


def _safe_name(name):
    """Sanitize a user-typed save name into a safe file stem."""
    return re.sub(r"[^\w\- ]+", "", str(name)).strip()[:60]


def _prepare_send_pricing(ctx, groups, pricing_context, stop_check):
    """Fetch independent providers concurrently; publish only after both settle."""
    client = ctx["client"]
    pricing_cfg = deepcopy(ctx["cfg"].get("pricing", {}) or {})
    basis = pricing_cfg.get("display_value_basis", "rolimons_value")
    item_ids = {str(i) for g in groups for side in ("offer", "require") for i in g.get(side, {})}
    def rolimons():
        if stop_check():
            return {}
        try:
            return client.fetch_rolimons_item_details() or {}
        except Exception:
            return {}
    def routility():
        if stop_check():
            return None
        try:
            return _routility_service().catalog(stop_check=stop_check)
        except RoutilityUnavailable:
            return None
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="pricing-setup") as pool:
        r = pool.submit(rolimons)
        rt = pool.submit(routility)
        details, catalog = r.result(), rt.result()
    if stop_check():
        return
    source_prices, usd_prices = {}, {}
    for item_id in item_ids:
        row = details.get(item_id) or []
        value = row[3] if len(row) > 3 else None
        rap = row[2] if len(row) > 2 else None
        if isinstance(value, (int, float)) and value >= 0:
            source_prices[item_id] = str(value)
        elif isinstance(rap, (int, float)) and rap >= 0:
            source_prices[item_id] = str(rap)
    if catalog:
        rows = catalog.get("items", {})
        if basis == "routility_value":
            source_prices = {i: str(rows[i]["value"]) for i in item_ids
                             if i in rows and rows[i].get("value") is not None}
        usd_prices = {i: str(rows[i]["usd"]) for i in item_ids
                      if i in rows and usd_available(rows[i])}
    badges = _item_badge_snapshot(ctx, catalog, details)
    pricing_context = _attach_runtime_pricing(
        pricing_context, groups, basis, source_prices, usd_prices,
        pricing_cfg.get("robux_conversion", {}) or {})
    for group in groups:
        ids = set(group.get("offer", {})) | set(group.get("require", {}))
        rap_prices = {str(i): str(details[str(i)][2]) for i in ids
                      if len(details.get(str(i)) or []) > 2 and isinstance(details[str(i)][2], (int, float))
                      and details[str(i)][2] >= 0}
        pricing_context[group["name"]]["offer_rap"] = _pricing_total(rap_prices, group.get("offer", {}), 0, {})
        pricing_context[group["name"]]["request_rap"] = _pricing_total(rap_prices, group.get("require", {}), 0, {})
        pricing_context[group["name"]]["item_badges"] = {
            str(i): list(badges["items"].get(str(i), [])) for i in ids}
    ctx["bot"].set_pricing_context(pricing_context)
    bundle_ids = getattr(client, "bundle_ids", None) or set()
    suspicious = [str(i) for g in groups for i in set(g.get("offer", {})) | set(g.get("require", {}))
                  if int(i) > 10**12 and str(i) not in bundle_ids]
    if suspicious:
        _log_line(f"[send] WARNING {len(suspicious)} UAID-shaped ids; check queued item identities.")


def _send_preparation_signature(ctx):
    """Only execution inputs invalidate review; theme and display-source edits do not."""
    cfg = ctx["cfg"]
    path = core_config.config_path()
    if os.path.isfile(path):
        cfg = core_config._upgrade_loaded(core_config._read_json(path))
    limits = cfg.get("trading_limits", {})
    pricing = {key: value for key, value in cfg.get("pricing", {}).items()
               if key != "display_value_basis"}
    material = {
        "queue": state.load_queue(), "groups": state.load_trade_groups(),
        "filters": cfg.get("filters", {}), "delays": cfg.get("delays", {}),
        "pricing": pricing, "credentials": cfg.get("credentials", {}),
        "rolimons": cfg.get("rolimons", {}),
        "limits": {"only_one_trade_per_tradegroup": bool(limits.get("only_one_trade_per_tradegroup", True)),
                   "max_trades_from_file": bool(limits.get("max_trades_from_file", False))},
        "excluded_copies": sorted(state.session_hard_ccids.copy()),
        "included_holds": sorted(state.session_hold_included.copy()),
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode()).hexdigest()


def _setup_data(data):
    """Allowlisted fields of a setup save; anything else (injected session
    ccids, hold flags, unknown keys) is dropped on write and on read."""
    legacy = ("version", "created", "assets", "combo_targets",
              "combo_targets_by_item", "selected", "ran_upgrades", "generated")
    version = data.get("version", 1)
    if type(version) is not int or version < 1 or version > 6:
        raise ValueError("unsupported setup version")
    result = {k: data[k] for k in legacy if k in data} if version < 6 else {
        k: data[k] for k in ("version", "created", "generated") if k in data}
    if version < 6:
        return result
    from core.pricing import BASES

    def ids(values):
        if not isinstance(values, list) or any(
                not isinstance(value, (str, int)) or not str(value).isdigit()
                or int(value) <= 0 for value in values):
            raise ValueError("invalid saved asset IDs")
        return list(dict.fromkeys(str(int(value)) for value in values))

    def decimals(mapping, basis):
        if not isinstance(mapping, dict):
            raise ValueError("saved prices must be an object")
        out = {}
        for key, value in mapping.items():
            if not str(key).isdigit() or int(key) <= 0 or not isinstance(value, str):
                raise ValueError("invalid saved price field")
            try:
                amount = Decimal(value)
            except InvalidOperation:
                raise ValueError("invalid saved decimal") from None
            if not amount.is_finite() or amount <= 0:
                raise ValueError("saved prices must be positive finite decimals")
            basis_amount(value, basis)
            out[str(int(key))] = value
        return out

    for field in ("display_value_basis", "active_generation_basis"):
        if field in data and data[field] not in BASES:
            raise ValueError("invalid pricing basis")
        if field in data:
            result[field] = data[field]
    raw_inputs = data.get("pricing_inputs", {})
    if not isinstance(raw_inputs, dict) or set(raw_inputs) - set(BASES):
        raise ValueError("invalid pricing inputs")
    allowed = {"selected", "overrides", "combo_targets", "combo_targets_by_item",
               "combo_max_item_value", "max_target_value", "target_aims", "upgrade", "ran_upgrades",
               "usd_options"}
    clean_inputs = {}
    for basis, values in raw_inputs.items():
        if not isinstance(values, dict):
            raise ValueError("invalid basis input fields")
        if "usd_options" in values:
            if basis != "routility_usd":
                raise ValueError("USD options are only valid for the USD basis")
            if not isinstance(values["usd_options"], dict):
                raise ValueError("invalid USD options")
            normalize_usd_options(values["usd_options"])
            clean_usd_options = dict(values["usd_options"])
        else:
            clean_usd_options = None
        values = {key:value for key,value in values.items() if key in allowed}
        clean = {}
        if clean_usd_options is not None:
            clean["usd_options"] = clean_usd_options
        if "selected" in values:
            clean["selected"] = ids(values["selected"])
        if "overrides" in values:
            clean["overrides"] = decimals(values["overrides"], basis)
        for field in ("combo_targets", "combo_targets_by_item"):
            if field in values:
                entries = values[field]
                if not isinstance(entries, dict):
                    raise ValueError("invalid combo targets")
                if field == "combo_targets":
                    clean[field] = {k: entries[str(k)] if str(k) in entries else entries[k]
                                    for k in entries if str(k) in ("2","3","4")}
                    if len(clean[field]) != len(entries):
                        raise ValueError("invalid combo target size")
                    for raw in clean[field].values():
                        if not isinstance(raw, str) or (raw and not re.fullmatch(r"\d+(?:\.\d+)?", raw)):
                            raise ValueError("invalid combo target")
                        if raw:
                            basis_amount(raw, basis)
                else:
                    nested = {}
                    for item_id, targets in entries.items():
                        if not str(item_id).isdigit() or int(item_id) <= 0 or not isinstance(targets, dict):
                            raise ValueError("invalid per-item combo targets")
                        if set(targets) - {"2","3","4",2,3,4}:
                            raise ValueError("invalid combo target size")
                        if any(not isinstance(v, str) or (v and not re.fullmatch(r"\d+(?:\.\d+)?", v))
                               for v in targets.values()):
                            raise ValueError("invalid combo target")
                        for raw in targets.values():
                            if raw:
                                basis_amount(raw, basis)
                        nested[str(int(item_id))] = {str(k):v for k,v in targets.items()}
                    clean[field] = nested
        for field in ("combo_max_item_value", "max_target_value"):
            if field in values:
                clean[field] = (decimals({"1": values[field]}, basis)["1"]
                                if values[field] is not None else None)
        if "target_aims" in values:
            clean["target_aims"] = decimals(values["target_aims"], basis)
        if "upgrade" in values:
            up = values["upgrade"]
            if not isinstance(up, dict):
                raise ValueError("invalid saved upgrade settings")
            clean["upgrade"] = {key:value for key,value in up.items()
                                 if key in {"max_target_value", "upgrade_targets", "max_item_percentage", "robux", "robux_group_amount"}}
            if "max_target_value" in up and up["max_target_value"] is not None:
                clean["upgrade"]["max_target_value"] = decimals({"1": up["max_target_value"]}, basis)["1"]
            if "robux" in up and (type(up["robux"]) is not int or up["robux"] < 0):
                raise ValueError("invalid saved Robux amount")
            if "robux_group_amount" in up and (type(up["robux_group_amount"]) is not int
                                                or up["robux_group_amount"] < 1):
                raise ValueError("invalid saved Robux group size")
            if "upgrade_targets" in up:
                targets=up["upgrade_targets"]
                if not isinstance(targets,dict) or set(targets)-{"3_items","4_items"}:
                    raise ValueError("invalid upgrade targets")
                for target in targets.values():
                    if not isinstance(target,str) or not re.fullmatch(r"\d+(?:\.\d+)?%?(?:-\d+(?:\.\d+)?%?)?",target):
                        raise ValueError("invalid upgrade target range")
            if "max_item_percentage" in up:
                try:
                    pct=Decimal(str(up["max_item_percentage"]))
                except InvalidOperation:
                    raise ValueError("invalid max item percentage") from None
                if not pct.is_finite() or pct < 0 or pct > 100:
                    raise ValueError("invalid max item percentage")
        if "ran_upgrades" in values:
            if type(values["ran_upgrades"]) is not bool:
                raise ValueError("invalid generation flag")
            clean["ran_upgrades"] = values["ran_upgrades"]
        clean_inputs[basis] = clean
    if "pricing_inputs" in data:
        result["pricing_inputs"] = clean_inputs
    if "version" in data:
        result["version"] = 6
    return result


def _validated_pricing_inputs(raw, basis):
    if not isinstance(raw, dict):
        raise ValueError("generation settings must be an object")
    clean = _setup_data({"version": 6, "pricing_inputs": {basis: raw}})
    return clean.get("pricing_inputs", {}).get(basis, {})


def _validate_settings_patch(body):
    """Validate pricing/detector edits before touching the live or disk config."""
    if not isinstance(body, dict):
        raise ValueError("settings must be an object")
    body = deepcopy(body)
    for section in ("trading_limits", "delays", "filters", "finders", "app",
                    "drop_detection", "routility_drop_detection", "pricing"):
        if section in body and not isinstance(body[section], dict):
            raise ValueError(f"{section} must be an object")
    for mode in ("upgrade", "combo"):
        finder = body.get("finders", {}).get(mode, {})
        if not isinstance(finder, dict):
            raise ValueError("finder settings must be an object")
        for key in ("blacklisted_ids", "whitelisted_ids"):
            if key in finder:
                finder[key] = core_config.drop_exclusion_ids(finder[key], strict=True)
    filters = body.get("filters", {})
    if "exclude_top_value_count" in filters and not valid_count(filters["exclude_top_value_count"]):
        raise ValueError("Choose a supported recipient exclusion count")
    recipient_metrics.validate(filters)
    pricing = body.get("pricing", {})
    if "display_value_basis" in pricing and pricing["display_value_basis"] not in BASES:
        raise ValueError("invalid display pricing basis")
    if "robux_conversion" in pricing:
        conversion = pricing["robux_conversion"]
        if not isinstance(conversion, dict):
            raise ValueError("Robux conversion must be an object")
        if "enabled" in conversion and type(conversion["enabled"]) is not bool:
            raise ValueError("conversion enabled must be a boolean")
        if "usd_per_1000" in conversion:
            money(conversion["usd_per_1000"])
    if "basis_inputs" in pricing:
        _setup_data({"version": 6, "pricing_inputs": pricing["basis_inputs"]})
    for section in ("drop_detection", "routility_drop_detection"):
        detector = body.get(section, {})
        if "enabled" in detector and type(detector["enabled"]) is not bool:
            raise ValueError("detector enabled must be a boolean")
        if "max_value_threshold" in detector:
            amount = money(detector["max_value_threshold"], allow_zero=True)
            if amount != amount.to_integral_value():
                raise ValueError("detector threshold must be an integer")
            detector["max_value_threshold"] = int(amount)
        if "drop_whitelist" in detector:
            detector["drop_whitelist"] = core_config.drop_exclusion_ids(
                detector["drop_whitelist"], strict=True)
        if "price_ranges" in detector:
            ranges = detector["price_ranges"]
            if not isinstance(ranges, dict):
                raise ValueError("detector price ranges must be an object")
            for key, tolerance in ranges.items():
                if not re.fullmatch(r"\d+-\d+", key):
                    raise ValueError("invalid detector price range")
                low, high = map(int, key.split("-"))
                if low > high:
                    raise ValueError("detector range bounds are reversed")
                if tolerance is None:
                    continue  # Explicit merge-patch deletion of this range.
                amount = money(tolerance, allow_zero=True)
                if amount != amount.to_integral_value():
                    raise ValueError("detector tolerance must be an integer")
                ranges[key] = int(amount)
    return body


def _pricing_total(prices, quantities, robux, conversion):
    """Return an exact USD total, or None rather than an incomplete subtotal."""
    try:
        total = Decimal(0)
        for item_id, quantity in quantities.items():
            raw = prices.get(str(item_id))
            if raw is None:
                return None
            price = Decimal(str(raw))
            if not price.is_finite() or price < 0:
                return None
            total += price * int(quantity)
        robux = int(robux or 0)
        if robux:
            if not conversion.get("enabled"):
                return None
            rate = Decimal(str(conversion.get("usd_per_1000", "")))
            if not rate.is_finite() or rate <= 0:
                return None
            total += Decimal(robux) * rate / Decimal(1000)
        return format(total, "f")
    except (InvalidOperation, TypeError, ValueError):
        return None


def _attach_runtime_pricing(context_by_name, groups, display_basis,
                            source_prices, usd_prices, conversion):
    """Add one send-start market snapshot without editing executable groups."""
    out = deepcopy(context_by_name)
    usd_available = any(value is not None for value in usd_prices.values())
    for group in groups:
        name = group["name"]
        context = out.setdefault(name, {})
        offer, require = group.get("offer", {}), group.get("require", {})
        if display_basis == "routility_usd":
            display_prices = usd_prices
            offer_display = _pricing_total(display_prices, offer, group.get("offer_robux"), conversion)
            require_display = _pricing_total(display_prices, require, group.get("require_robux"), conversion)
        else:
            display_prices = source_prices
            offer_display = _pricing_total(display_prices, offer, 0, {})
            require_display = _pricing_total(display_prices, require, 0, {})
            if offer_display is not None:
                offer_display = format(Decimal(offer_display) + Decimal(group.get("offer_robux") or 0), "f")
            if require_display is not None:
                require_display = format(Decimal(require_display) + Decimal(group.get("require_robux") or 0), "f")
        offer_usd = _pricing_total(usd_prices, offer, group.get("offer_robux"), conversion)
        require_usd = _pricing_total(usd_prices, require, group.get("require_robux"), conversion)
        context.update({
            "display_basis": display_basis,
            "display_unit": "usd" if display_basis == "routility_usd" else "value",
            "display_source": {"rolimons_value":"Rolimons Value",
                               "routility_value":"RoUtility Value",
                               "routility_usd":"RoUtility USD"}.get(display_basis, "Value"),
            "offer_display_value": offer_display,
            "request_display_value": require_display,
            "usd_available": usd_available or display_basis == "routility_usd",
            "offer_usd": offer_usd,
            "request_usd": require_usd,
            "usd_complete": offer_usd is not None and require_usd is not None,
            "conversion": deepcopy(conversion),
        })
    return out


_CALLBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")
_MUTATING_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def _host_only(host):
    """Bare hostname out of a Host header / netloc value (drops any :port)."""
    host = (host or "").strip().lower()
    if host.startswith("["):                 # [::1]:5000
        return host.split("]")[0] + "]"
    return host.split(":")[0]


def _host_allowed(host):
    """This is a localhost service: a foreign Host means either a DNS
    rebinding attempt or a direct hit from elsewhere."""
    return _host_only(host) in _CALLBACK_HOSTS


def _same_origin_write():
    """Loopback services on other ports do not own this app's settings."""
    return (request.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
            and request.headers.get("Origin", request.host_url[:-1]) == request.host_url[:-1])


def create_app(*, warm_context=False):
    app = Flask(__name__)
    from webui import discord_connections
    discord_connections.register(app)
    # Cap the request body. Same value the Rolimons app uses. The largest real
    # payload here is the trade-groups/save payload at a few tens of KB, and the
    # multi-megabyte owner caches are read from disk and never posted, so this
    # leaves enormous headroom while still refusing a runaway body.
    app.config["MAX_CONTENT_LENGTH"] = 26 * 1024 * 1024

    @app.before_request
    def _req_timer():
        g._req_t0 = time.perf_counter()

    @app.before_request
    def _local_only():
        """Reject foreign hosts (DNS rebinding) and cross-site writes (CSRF).
        The UI is same-origin, so nothing legitimate is affected; a visited web
        page can no longer drive the app (the old force=True parsing let a
        text/plain cross-site POST do exactly that)."""
        if not _host_allowed(request.host):
            return jsonify({"error": "forbidden host"}), 403
        if request.method in _MUTATING_METHODS and not _same_origin_write():
            return jsonify({"error": "cross-site request blocked"}), 403
        return None

    @app.get("/")
    def index():
        # Rendering the loading cover must not wait for CSRF/client warmup.
        cfg = core_config.ensure_ready()
        theme = cfg.get("app", {}).get("theme")
        if theme not in ("light", "dark"):
            theme = "dark"
        startup_config = {key: cfg[key] for key in ('pricing', 'finders', 'filters', 'trading_limits') if key in cfg}
        startup_config['app'] = {key: cfg.get('app', {}).get(key) for key in ('theme', 'user_id')}
        resp = make_response(render_template("index.html", theme=theme, startup_config=startup_config))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def current_workspace():
        raw = workspace.read()
        if raw is None:
            return None
        saved = workspace.normalize(raw, _setup_data)
        user_id = str(core_config.ensure_ready().get('app', {}).get('user_id') or '')
        return saved if saved.get('user_id') == user_id else None

    @app.get('/api/workspace')
    def workspace_get():
        active = _ctx.get('bot')
        active = bool(active and active.status().get('running'))
        try:
            saved = current_workspace()
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return jsonify({'workspace': None, 'active': active, 'queue': state.queue_snapshot(),
                            'warning': 'Could not read the last workspace.'})
        return jsonify({'workspace': saved, 'summary': workspace.summary(saved) if saved else None,
                        'active': active, 'queue': state.queue_snapshot()})

    @app.post('/api/workspace')
    def workspace_save():
        if request.content_length is not None and request.content_length > workspace.MAX_BYTES:
            return jsonify({'error': 'Workspace is too large.'}), 413
        body = request.get_json(silent=True)
        try:
            saved = workspace.normalize(body, _setup_data)
            # The committed server queue wins over an old browser's copy.
            with workspace.lock:
                queue = state.queue_snapshot()
                saved['queue'] = workspace.trades(queue['contributions'] or queue['queue'])
                user_id = core_config.ensure_ready().get('app', {}).get('user_id')
                saved = workspace.save(saved, user_id)
        except (ValueError, TypeError, KeyError, RecursionError):
            return jsonify({'error': 'Invalid workspace.'}), 400
        except OSError:
            return jsonify({'error': 'Could not save the workspace.'}), 500
        return jsonify({'ok': True, 'id': saved['id']})

    @app.post('/api/workspace/restore')
    def workspace_restore():
        with _lock, workspace.lock:
            bot = _ctx.get('bot')
            if bot and bot.status().get('running'):
                return jsonify({'error': 'A run is already active.'}), 409
            if state.load_queue():
                return jsonify({'error': 'Trades are already staged. Reload the workspace.'}), 409
            body = request.get_json(silent=True)
            try:
                saved = current_workspace()
                if not isinstance(body, dict) or not saved or body.get('id') != saved.get('id'):
                    return jsonify({'error': 'The saved workspace changed. Reload the app.'}), 409
                queue = state.replace_queue_contributions(saved['queue'])
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                return jsonify({'error': 'Could not restore the workspace.'}), 400
            return jsonify({'workspace': saved, 'queue': queue})

    @app.delete('/api/workspace')
    def workspace_clear():
        with _lock:
            bot = _ctx.get('bot')
            if (bot and bot.status().get('running')) or state.load_queue():
                return jsonify({'error': 'The current workspace is in use.'}), 409
            try:
                workspace.clear()
            except OSError:
                return jsonify({'error': 'Could not clear the saved workspace.'}), 500
        return jsonify({'ok': True})

    # ---- config ----
    @app.get("/api/config")
    def get_config():
        ctx = _build_context()
        cfg = dict(ctx["cfg"])
        if request.args.get("full") == "1":
            # settings page: real values (single-user local tool)
            return jsonify(cfg)
        # never leak secrets to the UI wholesale; mask cookie values
        masked = core_config._deep_merge(core_config._DEFAULTS, {})
        masked.update({k: v for k, v in cfg.items() if k not in ("credentials", "rolimons")})
        masked["credentials"] = {k: ("•" * 8 if v else "") for k, v in cfg["credentials"].items()}
        masked["rolimons"] = {k: ("•" * 8 if v else "") for k, v in cfg["rolimons"].items()}
        # webhook_url is a bearer secret too: anyone holding it can post.
        masked["discord"] = {k: ("•" * 8 if v else v) for k, v in cfg.get("discord", {}).items()}
        masked["app"] = cfg.get("app", {})
        return jsonify(masked)

    @app.post("/api/config")
    def save_config():
        body = request.get_json()
        try:
            body = _validate_settings_patch(body)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        with _lock:
            ctx = _build_context()
            locked = recipient_metrics.KEYS | {"exclude_top_value_count"}
            if locked.intersection(body.get("filters", {})) and ctx["bot"].status().get("running"):
                return jsonify({"error": "Stop the current run before changing recipient exclusions"}), 409
            # The client context may predate an extension sync. Read without
            # migration/first-run side effects; fake contexts can have no file.
            path = core_config.config_path()
            try:
                latest = (core_config._upgrade_loaded(core_config._read_json(path))
                          if os.path.isfile(path) else ctx["cfg"])
            except (OSError, ValueError, core_config.ConfigError):
                return jsonify({"error": "Cannot read data/config.json. Restore a valid backup."}), 400
            cfg = deepcopy(latest)
            cred_changed = False
            for section in ("trading_limits", "delays", "filters", "finders",
                            "app", "drop_detection", "routility_drop_detection", "pricing"):
                if section in body:
                    cfg[section] = core_config._deep_merge(cfg.get(section, {}), body[section])
            if recipient_metrics.KEYS.intersection(body.get("filters", {})):
                try:
                    recipient_metrics.validate(cfg["filters"])
                except recipient_metrics.MetricsError as exc:
                    return jsonify({"error": str(exc)}), 400
            for section in ("drop_detection", "routility_drop_detection"):
                if section not in cfg:
                    continue
                ranges = cfg.get(section, {}).get("price_ranges", {})
                cfg[section]["price_ranges"] = {key: value for key, value in ranges.items()
                                                if value is not None}
            # credentials/rolimons: empty string or null = leave unchanged (never wipe cookie)
            for section in ("credentials", "rolimons"):
                if section in body and isinstance(body[section], dict):
                    for k, v in body[section].items():
                        if v is None or (isinstance(v, str) and v.strip() == ""):
                            continue
                        if cfg.get(section, {}).get(k) != v:
                            cred_changed = True
                        cfg.setdefault(section, {})[k] = v
            # discord webhook_url is a bearer secret: blank = leave unchanged.
            if isinstance(body.get("discord"), dict):
                for k, v in body["discord"].items():
                    if k in ("webhook_url", "bot_token") and (
                            v is None or (isinstance(v, str) and v.strip() == "")
                            or (isinstance(v, str) and set(v.strip()) <= {"*"})):
                        continue
                    cfg.setdefault("discord", {})[k] = v
            core_config.save_config(cfg)
            ctx["cfg"].clear()
            ctx["cfg"].update(cfg)
            if body.get("filters") and isinstance(ctx["bot"], TradeBotService):
                ctx["bot"].invalidate_idle_preview()
        if cred_changed:
            _build_context(force=True)
        return jsonify({"ok": True})

    # ---- CCID exclusion gate ----
    @app.get("/api/gate")
    def gate_fetch():
        try:
            user_id = int(request.args["user_id"])
        except (KeyError, ValueError):
            return jsonify({"error": "user_id must be an integer"}), 400
        try:
            ctx = _build_context()
            t0 = time.perf_counter()
            instances = ccid_gate.fetch_instances(ctx["client"], user_id)
            log = getattr(ctx["client"], "_log", None)
            if log:
                log(f"[Gate] {len(instances)} instances in "
                    f"{(time.perf_counter() - t0) * 1000:.0f}ms")
        except Exception as e:
            return jsonify({"error": f"fetch failed: {e}"}), 502
        badge_snapshot = _item_badge_snapshot(ctx)
        # on-hold copies start hard-excluded (clock badge on the card) unless
        # the user explicitly re-included them by un-Xing earlier this session
        for inst in instances:
            if inst["is_on_hold"] and inst["ccid"] not in state.session_hold_included:
                state.session_hard_ccids.add(inst["ccid"])
        for inst in instances:
            inst["badges"] = list(badge_snapshot["items"].get(str(inst.get("asset_id")), []))
            # held copies start excluded from UPGRADE generation too, unless
            # explicitly re-included by un-Xing earlier this session
            inst["upgrade_excluded"] = (
                inst["ccid"] in state.session_upgrade_ccids
                or (inst["is_on_hold"]
                    and inst["ccid"] not in state.session_upgrade_hold_included))
            inst["hard_excluded"] = inst["ccid"] in state.session_hard_ccids
        with _gate_lock:
            _last_gate_instances.clear()
            _last_gate_instances.extend(instances)
        return jsonify({"instances": instances})

    @app.post("/api/gate/exclusion")
    def gate_toggle():
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or type(body.get("excluded")) is not bool
                or body.get("scope", "hard") not in ("hard", "upgrade")):
            return jsonify({"error": "Invalid copy exclusion"}), 400
        scope = body.get("scope", "hard")
        excluded = body["excluded"]
        ccids = body.get("ccids") or [body.get("ccid")]
        if not isinstance(ccids, list) or not 1 <= len(ccids) <= 1000 or any(
                not isinstance(ccid, str) or not ccid or len(ccid) > 160 for ccid in ccids):
            return jsonify({"error": "Invalid copy IDs"}), 400
        held = {i["ccid"] for i in _gate_snapshot() if i.get("is_on_hold")}
        cancelled = False
        with _lock:
            bot = _ctx.get("bot")
            status = bot.status() if bot else {}
            if scope == "hard" and status.get("running"):
                if not status.get("awaiting_review"):
                    return jsonify({"error": "Stop sending before changing offered copies"}), 409
                try:
                    bot.cancel_preparation()
                    cancelled = True
                except RuntimeError as exc:
                    return jsonify({"error": str(exc)}), 409
            for ccid in ccids:
                state.toggle_session_ccid(scope, ccid, excluded)
                if scope == "hard":
                    if excluded:
                        state.session_hold_included.discard(ccid)
                    elif ccid in held:
                        state.session_hold_included.add(ccid)
                elif scope == "upgrade":
                    if excluded:
                        state.session_upgrade_hold_included.discard(ccid)
                    elif ccid in held:
                        state.session_upgrade_hold_included.add(ccid)
        return jsonify({"ok": True, "preparation_cancelled": True} if cancelled else {"ok": True})

    @app.get("/api/pricing/catalog")
    def pricing_catalog():
        try:
            service = _routility_service()
            catalog = service.catalog()
            badge_snapshot = _item_badge_snapshot(_build_context(), catalog)
            bundles = {str(item_id) for item_id in getattr(_build_context()["client"], "bundle_ids", set())}
            rows = {}
            for item_id, row in catalog["items"].items():
                rows[item_id] = {
                    **row,
                    "is_bundle": str(item_id) in bundles or row.get("bundleId") == str(item_id),
                    "usd_available": usd_available(row),
                    "usd_eligible": usd_eligible(row),
                }
            return jsonify(wire({"items": rows, "fetched_at": catalog["fetched_at"],
                                 "stale": catalog["stale"],
                                 "catalog_revision": catalog["revision"],
                                 "item_badges": badge_snapshot["items"],
                                 "rolimons_at": badge_snapshot["rolimons_at"],
                                 "routility_at": badge_snapshot["routility_at"],
                                 "routility_stale": badge_snapshot["routility_stale"],
                                 "routility_available": badge_snapshot["routility_available"]}))
        except RoutilityUnavailable as exc:
            return jsonify({"error": str(exc)}), 503

    # ---- finders ----

    @app.post("/api/review/compare")
    def review_compare():
        body=request.get_json(silent=True)
        if not isinstance(body,dict):return jsonify({"error":"Comparison options must be an object"}),400
        basis=body.get('basis');entries=body.get('entries')
        if basis not in BASES:return jsonify({"error":"Unknown comparison source"}),400
        try:validate_entries(entries)
        except (ValueError,TypeError,KeyError):return jsonify({"error":"Invalid comparison trades; use batches of at most 100"}),400
        try:
            pool=_catalog_pool()
            catalog=_routility_service().catalog() if basis!='rolimons_value' else None
            result=compare_entries(entries,basis,pool,catalog,_build_context()['cfg'].get('pricing',{}).get('robux_conversion',{}))
            return jsonify(result)
        except RoutilityUnavailable:return jsonify({"error":"RoUtility pricing unavailable. Retry the comparison."}),503
        except (ValueError,TypeError,KeyError):return jsonify({"error":"Could not calculate the comparison."}),400

    @app.post("/api/combo/generate")
    def combo_generate():
        body = request.get_json(silent=True) or {}
        basis = body.get("basis", "rolimons_value")
        if basis not in BASES:
            return jsonify({"error": "invalid pricing basis"}), 400
        try:
            generation_settings = _validated_pricing_inputs(
                body.get("generation_settings", {}), basis)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        anchor_id = body.get("anchor_asset_id")
        if not anchor_id:
            return jsonify({"error": "no anchor item selected"}), 400
        try:
            anchor_id = int(anchor_id)
        except (TypeError, ValueError):
            return jsonify({"error": "invalid anchor item"}), 400
        ctx = _build_context()
        details = ctx["client"].fetch_rolimons_item_details() or {}
        if not details and basis == "rolimons_value":
            return jsonify({"error": ctx["client"].get_rolimons_fetch_error()
                            or "Rolimons fetch failed - try again"}), 502
        cfg_combo = ctx["cfg"].get("finders", {}).get("combo", {})
        exclude_bundles = bool(cfg_combo.get("exclude_bundles", True))
        client = ctx["client"]
        pool = upgrade_finder.build_rolimons_pool(
            details, exclude_bundles=exclude_bundles,
            bundle_ids=getattr(client, "bundle_ids", None))
        pool.pop(anchor_id, None)  # the anchor is what you GIVE, never part of its own receive combos
        # what the filters removed this generation - surfaced by the send-tab export
        client.last_gen_bundles = (
            sorted(v["name"] for v in pool.values() if v.get("is_bundle"))
            if exclude_bundles else [])
        cache = getattr(client, "_details_cache", None)
        generation = {"itemdetails_fetched_at": cache[0] if cache else None,
                      "drop_detection": {}, "basis": basis,
                      "unit": "usd" if basis == "routility_usd" else "value"}
        catalog = None
        snapshot = None
        if basis != "rolimons_value":
            try:
                service = _routility_service()
                catalog = service.catalog(for_generation=True)
                usd_options = (normalize_usd_options(generation_settings.get("usd_options"))
                               if basis == "routility_usd" else None)
                snapshot = make_snapshot(
                    basis, {}, catalog,
                    ctx["cfg"].get("pricing", {}).get("robux_conversion", {}),
                    now=time.time(), usd_options=usd_options)
            except RoutilityUnavailable as exc:
                return jsonify({"error": str(exc)}), 503
            generation["pricing"] = {
                "basis": basis, "unit": snapshot["unit"],
                "catalog_at": snapshot["catalog_at"],
                "classification_source": snapshot["classification_source"],
                "catalog_revision": snapshot["catalog_revision"],
                "catalog_at": snapshot["catalog_at"],
                "conversion": snapshot["conversion"],
                **({"usd_options": snapshot["usd_options"]} if basis == "routility_usd" else {}),
                "input_overrides": dict(generation_settings.get("overrides", {}) or {}),
                "targets": dict(body.get("targets") or {}),
                "combo_max_item_value": generation_settings.get("combo_max_item_value"),
            }
            for raw_id, raw_value in (generation_settings.get("overrides", {}) or {}).items():
                try:
                    value = basis_amount(raw_value, basis)
                    item_id = str(int(raw_id))
                    if item_id not in snapshot["prices"]:
                        raise ValueError
                    snapshot["prices"][item_id] = value
                except (TypeError, ValueError, InvalidOperation):
                    return jsonify({"error": "invalid source price override"}), 400

            pool = upgrade_finder.build_source_pool(
                pool, snapshot, catalog["items"], exclude_bundles=exclude_bundles,
                bundle_ids=getattr(client, "bundle_ids", None))
            pool.pop(anchor_id, None)

        dd = ({"enabled": False} if basis == "routility_usd" else
              (ctx["cfg"].get("routility_drop_detection") or {}) if basis == "routility_value" else
              (ctx["cfg"].get("drop_detection") or cfg_combo.get("drop_detection") or {}))
        dd_args = {"items": pool, "dd_config": dd,
                   # Only include takes precedence over exclusions in combo_finder.
                   "already_blacklisted": (set(cfg_combo.get("blacklisted_ids") or [])
                                           - set(cfg_combo.get("whitelisted_ids") or [])),
                   "status": generation["drop_detection"]}
        if basis == "routility_value":
            dd_args["assigned_values_available"] = drop_detection.has_routility_values(
                (catalog or {}).get("items"))
            detector_items={item_id:{**row,"value":snapshot["prices"].get(str(item_id),row.get("value"))}
                            for item_id,row in pool.items()}
            dd_args["items"]=detector_items
            detected=drop_detection.apply_drop_detection(**dd_args)
            filtered={item_id:pool[item_id] for item_id in detected if item_id in pool}
        else:
            filtered = drop_detection.apply_drop_detection(**dd_args)
        client.last_gen_drops = sorted(
            pool[k]["name"] for k in set(pool) - set(filtered) if k in pool)
        pool = filtered
        # Receive-side candidates: EVERY valued Rolimons item (values sit in
        # ~500/1000 steps so exact-sum targets hit). No RAP substitution.
        # Original Downgrade Maker parity: demand -1 items excluded unless
        # include_unassigned_demand is set.
        meta = {v["id"]: v for v in pool.values()}
        include_unassigned = bool(cfg_combo.get("include_unassigned_demand", False))
        if basis == "rolimons_value":
            items = [
                {"id": v["id"], "name": v["name"], "acronym": v.get("acronym") or "",
                 "value_typed": v["value"], "is_bundle": bool(v.get("is_bundle"))}
                for v in pool.values()
                if v.get("is_valued")
                and (include_unassigned or v.get("demand", -1) != -1)
            ]
        else:
            items = []
            for item_id, value in pool.items():
                demand = value.get("demand", -1)
                if not include_unassigned and demand == -1:
                    continue
                items.append({
                    "id": int(item_id),
                    "name": value["name"],
                    "acronym": value.get("acronym") or "",
                    "value_typed": value["value"],
                    "is_bundle": bool(value.get("is_bundle")),
                })
        if not items:
            return jsonify({"error": "no eligible items for this pricing basis"}), 502
        targets_raw = body.get("targets") or {}
        targets = {}
        for size in (2, 3, 4):
            raw = str(targets_raw.get(str(size), "")).strip()
            if basis == "rolimons_value":
                targets[size] = int(raw) if raw.isdigit() else None
            else:
                try:
                    target = basis_amount(raw, basis) if raw else None
                    targets[size] = target
                except (InvalidOperation, ValueError):
                    return jsonify({"error": "invalid combo target"}), 400
        # Safety net: a numeric value saved as text (e.g. "70000") must never
        # reach the finder - int > str raises TypeError and kills generation.
        max_item_value = (generation_settings.get("combo_max_item_value")
                         if basis != "rolimons_value" else cfg_combo.get("max_item_value"))
        try:
            if max_item_value is not None:
                max_item_value = basis_amount(max_item_value, basis)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        raw_results = combo_finder.generate_combos(
            items, targets,
            blacklisted_ids=cfg_combo.get("blacklisted_ids"),
            whitelisted_ids=cfg_combo.get("whitelisted_ids"),
            exclude_bundles=exclude_bundles,
            max_item_value=max_item_value,
        )
        entry = details.get(str(anchor_id)) or []
        a_name = entry[0] if (len(entry) > 0 and entry[0]) else f"ID:{anchor_id}"
        naming_item = {"id": anchor_id, "acronym": entry[1] if len(entry) > 1 else "",
                       "is_bundle": str(anchor_id) in {str(i) for i in (getattr(client, "bundle_ids", set()) or ())}}
        naming_catalog = catalog
        if not preferred_acronym(naming_item) and naming_catalog is None:
            try:
                naming_catalog = _routility_service().catalog()
            except RoutilityUnavailable:
                naming_catalog = {}
        naming_row = (naming_catalog or {}).get("items", {}).get(str(anchor_id), {})
        a_acr = preferred_acronym(naming_item, naming_row)
        # Anchor's Rolimons Value (idx3) drives the review row's Overpay math;
        # unvalued anchors (value -1, e.g. projected/RAP-only) fall back to RAP (idx2).
        a_val = entry[3] if (len(entry) > 3 and isinstance(entry[3], int)
                             and entry[3] >= 0) else None
        if a_val is None:
            a_val = entry[2] if (len(entry) > 2 and isinstance(entry[2], int)
                                  and entry[2] >= 0) else None
        if basis != "rolimons_value":
            a_val = snapshot["prices"].get(str(anchor_id))
            if a_val is None:
                return jsonify({"error": "anchor has no eligible price for this basis"}), 400
        a_rap = entry[2] if (len(entry) > 2 and isinstance(entry[2], int)
                             and entry[2] >= 0) else None
        anchor_is_rap_only = len(entry) > 3 and entry[3] == -1
        results = []
        # Rank within the anchor's WHOLE generated set (user spec), never per size.
        for rank_offset, r in enumerate(raw_results, 1):
            raps = [meta[i]["rap"] for i in r["item_ids"]
                    if i in meta and isinstance(meta[i].get("rap"), int) and meta[i]["rap"] >= 0]
            demands = [meta[i]["demand"] for i in r["item_ids"]
                       if i in meta and isinstance(meta[i].get("demand"), int) and meta[i]["demand"] >= 0]
            total = r["total_value"]
            # Same spread convention as upgrades: positive % = combo exceeds
            # the anchor (i.e. you are overpaying by that % on your item).
            overpay = ((total - a_val) / a_val) if (a_val is not None and a_val > 0 and total > 0) else None
            result_generation=dict(generation)
            if snapshot:
                effective_ids={str(anchor_id),*(str(i) for i in r["item_ids"])}
                result_generation["pricing"]={**generation["pricing"],
                    "effective_prices":{item_id:snapshot["prices"][item_id]
                                        for item_id in effective_ids if item_id in snapshot["prices"]}}
            results.append({
                "group_name": down_name({"name": a_name, "acronym": a_acr}, rank_offset),
                "size": r["size"],
                "item_ids": r["item_ids"],
                "item_names": [meta[i]["name"] for i in r["item_ids"] if i in meta],
                "base_id": anchor_id,
                "base_name": a_name,
                "anchor_value": a_val,
                "anchor_is_rap_only": anchor_is_rap_only,
                "overpay_pct": overpay,
                "total_value": total,
                "give_rap": a_rap,
                "get_rap": sum(raps),
                "avg_demand": round(sum(demands) / len(demands), 3) if demands else -1,
                "generation": result_generation,
            })
        dd_status = generation["drop_detection"]
        dd_err = (dd_status.get("reason")
                  if dd_status.get("state") in ("failed", "incomplete")
                  else None)
        return jsonify(wire({"results": results, "drop_detection_error": dd_err,
                             "generation": generation}))

    # ---- catalog search (custom-trade popup: item picker) ----
    def _catalog_pool():
        """Flat {asset_id: item_details} via the live client (cached in-client)."""
        client = _build_context()["client"]
        values = getattr(client, "rolimons_item_values", None)
        if not values:
            values = client.fetch_rolimons_item_details()
        return upgrade_finder.build_rolimons_pool(values, exclude_bundles=False,
                                                 bundle_ids=getattr(client, 'bundle_ids', set()))

    def _picker_catalog():
        # A newly migrated face may be available to RoUtility generation
        # before it appears in the Rolimon's catalog. Match its canonical ID.
        if request.args.get("exclusions") == "routility":
            catalog = _routility_service().catalog()
            pool = {int(key): {**item, "is_bundle": item.get("bundleId") == key}
                    for key, item in catalog["items"].items()}
            return pool, catalog
        pool = _catalog_pool()
        try:
            catalog = _routility_service().catalog()
        except RoutilityUnavailable:
            return pool, {}
        if request.args.get("exclusions") == "finders":
            # Finder lists apply across pricing modes. Include source-only items.
            for key, item in catalog["items"].items():
                if int(key) not in pool:
                    pool[int(key)] = {**item, "is_bundle": item.get("bundleId") == key}
        return pool, catalog

    def _catalog_row(pool, images, item_id, item_badges=None, routility_items=None):
        info = pool.get(item_id) or {}
        routility = (routility_items or {}).get(str(item_id), {})
        explicit_bundle = (
            info.get("is_bundle")
            and isinstance(routility, dict)
            and str(routility.get("id")) == str(item_id)
            and str(routility.get("bundleId")) == str(item_id)
        )
        if info.get("is_bundle") and not explicit_bundle:
            routility = {}
        aliases = [routility["acr"].strip().casefold()] if isinstance(routility.get("acr"), str) and routility["acr"].strip() else []
        return {
            "id": item_id,
            "name": info.get("name") or ("ID:" + str(item_id)),
            "acronym": preferred_acronym({**info, "id": item_id}, routility),
            "search_aliases": aliases,
            "is_bundle": bool(info.get("is_bundle")),
            "value": info.get("value") or 0,
            "rap": info.get("rap") or 0,
            "demand": info.get("demand"),
            "image_url": ccid_gate.image_url(images.get(str(item_id))),
            "badges": list((item_badges or {}).get(str(item_id), [])),
        }

    def _catalog_fill_images(rows, images):
        """Resolve missing thumbnails for catalog rows and cache them back.
        An entry past the TTL counts as missing too - its url now 403s."""
        now = time.time()
        stale = lambda r: (not ccid_gate.images_fresh(images.get(str(r["id"])), now))
        missing = [r["id"] for r in rows if not r.get("image_url") or stale(r)]
        if not missing:
            return
        try:
            client = _build_context()["client"]
            bundles = {row["id"] for row in rows if row.get("is_bundle")}
            got = client.fetch_thumbnails(missing, bundle_ids=bundles) or {}
        except Exception:
            return
        added = False
        for r in rows:
            url = got.get(str(r["id"]))
            if url and (not r.get("image_url") or stale(r)):
                r["image_url"] = url
                images[str(r["id"])] = {"url": url, "at": int(now)}
                added = True
        if added:
            try:
                ccid_gate._save_images_cache(images)
            except Exception:
                pass

    @app.get("/api/catalog/picker")
    def catalog_picker():
        """One local search index per provider. Never wait for thumbnail downloads."""
        try:
            pool, catalog = _picker_catalog()
        except Exception:
            return jsonify({"error": "Catalog unavailable"}), 502
        images = ccid_gate._load_images_cache()
        now = time.time()
        items = catalog.get("items", {})
        rows = []
        for item_id in pool:
            row = _catalog_row(pool, images, item_id, routility_items=items)
            entry = {key: row[key] for key in ("id", "name", "acronym", "search_aliases")}
            if row["image_url"] and ccid_gate.images_fresh(images.get(str(item_id)), now):
                entry["image_url"] = row["image_url"]
            rows.append(entry)
        return jsonify({"rows": rows})

    @app.get("/api/catalog/search")
    def catalog_search():
        q = (request.args.get("q") or "").strip().lower()
        try:
            limit = max(1, min(50, int(request.args.get("limit", 21))))
        except (TypeError, ValueError):
            limit = 21
        try:
            pool, routility_catalog = _picker_catalog()
        except Exception as e:
            return jsonify({"error": f"catalog unavailable ({e})"}), 502
        images = ccid_gate._load_images_cache()
        routility_items = routility_catalog.get("items", {})
        badge_snapshot = _item_badge_snapshot(_build_context(), catalog=routility_catalog)
        ranked = [[], [], [], []]
        excluded = set(request.args.get("skip", "").split(","))
        for item_id, info in pool.items():
            if str(item_id) in excluded:
                continue
            row = _catalog_row(pool, images, item_id, badge_snapshot["items"], routility_items)
            acronyms = [row["acronym"].strip().casefold(), *row["search_aliases"]]
            if not q:
                rank = 3
            elif q == str(item_id):
                rank = 0
            elif q in acronyms:
                rank = 1
            elif any(q in alias for alias in acronyms):
                rank = 2
            elif q in row["name"].casefold() or q in str(item_id):
                rank = 3
            else:
                continue
            ranked[rank].append(row)
        rows = [row for group in ranked for row in group][:limit]
        _catalog_fill_images(rows, images)
        return jsonify({"rows": rows, "item_badges": badge_snapshot["items"]})

    @app.post("/api/catalog/lookup")
    def catalog_lookup():
        body = request.get_json(silent=True) or {}
        try:
            pool, routility_catalog = _picker_catalog()
        except Exception as e:
            return jsonify({"error": f"catalog unavailable ({e})"}), 502
        images = ccid_gate._load_images_cache()
        routility_items = routility_catalog.get("items", {})
        badge_snapshot = _item_badge_snapshot(_build_context(), catalog=routility_catalog)
        rows = []
        seen = set()
        for raw in body.get("ids") or []:
            if isinstance(raw, (bool, float)):
                continue
            try:
                iid = int(raw)
            except (TypeError, ValueError):
                continue
            if iid not in pool or iid in seen:
                continue
            seen.add(iid)
            rows.append(_catalog_row(pool, images, iid, badge_snapshot["items"], routility_items))
        if body.get("include_images") is not False:
            _catalog_fill_images(rows, images)
        return jsonify({"rows": rows})

    @app.post("/api/upgrade/generate")
    def upgrade_generate():
        body = request.get_json(silent=True) or {}
        basis = body.get("basis", "rolimons_value")
        if basis not in BASES:
            return jsonify({"error": "invalid pricing basis"}), 400
        try:
            user_id = int(body["user_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "user_id must be an integer"}), 400
        ctx = _build_context()
        ucfg = dict(ctx["cfg"]["finders"]["upgrade"])
        settings = body.get("generation_settings", ctx["cfg"].get("pricing", {}).get(
            "basis_inputs", {}).get(basis, {}))
        try:
            if "value_overrides" in body:
                if not isinstance(settings, dict):
                    raise ValueError("generation settings must be an object")
                raw_overrides = body["value_overrides"]
                if not isinstance(raw_overrides, dict):
                    raise ValueError("price overrides must be an object")
                settings = {**settings, "overrides": {
                    key: str(basis_amount(value, basis)) for key, value in raw_overrides.items()}}
            settings = _validated_pricing_inputs(settings, basis)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        if isinstance(settings, dict) and isinstance(settings.get("upgrade"), dict):
            ucfg.update(settings["upgrade"])
        if basis != "rolimons_value":
            ucfg["max_target_value"] = settings.get("upgrade", {}).get(
                "max_target_value", settings.get("max_target_value"))
        elif "max_target_value" in settings and "max_target_value" not in settings.get("upgrade", {}):
            ucfg["max_target_value"] = settings["max_target_value"]
        try:
            if ucfg.get("max_target_value") is not None:
                ucfg["max_target_value"] = basis_amount(ucfg["max_target_value"], basis)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        overrides = {key: basis_amount(value, basis)
                     for key, value in settings.get("overrides", {}).items()}
        catalog = snapshot = None
        if basis != "rolimons_value":
            try:
                service = _routility_service()
                catalog = service.catalog(for_generation=True)
                conversion = ctx["cfg"].get("pricing", {}).get("robux_conversion", {})
                if basis == "routility_usd" and not conversion.get("enabled", False) \
                        and int(ucfg.get("robux") or 0) > 0:
                    return jsonify({"error": "Robux conversion is disabled"}), 400
                snapshot = make_snapshot(
                    basis, {}, catalog, conversion, now=time.time(),
                    usd_options=(normalize_usd_options(settings.get("usd_options"))
                                 if basis == "routility_usd" else None))
                for raw_id, raw_price in overrides.items():
                    price = basis_amount(raw_price, basis)
                    item_id = str(int(raw_id))
                    if item_id not in snapshot["prices"]:
                        raise ValueError("override item is not eligible for this basis")
                    snapshot["prices"][item_id] = price
                ucfg["drop_detection"] = (ctx["cfg"].get("routility_drop_detection", {})
                                          if basis == "routility_value" else {})
            except RoutilityUnavailable as exc:
                return jsonify({"error": str(exc)}), 503
            except (TypeError, ValueError, InvalidOperation) as exc:
                return jsonify({"error": f"invalid generation settings: {exc}"}), 400
        else:
            ucfg["drop_detection"] = (ctx["cfg"].get("drop_detection")
                                      or ucfg.get("drop_detection") or {})
        # explicit upgrade exclusions PLUS held copies not explicitly re-included
        held = {i["ccid"] for i in _gate_snapshot() if i.get("is_on_hold")}
        excluded = (set(state.session_upgrade_ccids)
                    | (held - state.session_upgrade_hold_included))
        generation = {"basis": basis, "unit": "usd" if basis == "routility_usd" else "value"}
        if snapshot:
            generation["pricing"] = {
                "basis": basis, "unit": snapshot["unit"],
                "catalog_at": snapshot["catalog_at"],
                "classification_source": snapshot["classification_source"],
                "catalog_revision": snapshot["catalog_revision"],
                "catalog_at": snapshot["catalog_at"],
                "conversion": snapshot["conversion"],
                **({"usd_options": snapshot["usd_options"]} if basis == "routility_usd" else {}),
                "input_overrides": dict(overrides),
                "target_aims": dict(settings.get("target_aims", {})),
                "upgrade_settings": dict(settings.get("upgrade", {})),
            }
        finder_kwargs = {
            "excluded_ccids": excluded,
            "value_overrides": overrides,
            "generation": generation,
        }
        if basis != "rolimons_value":
            finder_kwargs.update(basis=basis, pricing_snapshot=snapshot,
                                 target_aims=settings.get("target_aims", {}),
                                 routility_items=(catalog or {}).get("items", {}))
        results = upgrade_finder.generate_upgrades(ctx["client"], ucfg, user_id,
                                                   **finder_kwargs)
        named_results = [result for result in results if result.get("get_id") is not None]
        if named_results:
            naming_details = getattr(ctx["client"], "rolimons_item_values", None)
            if not isinstance(naming_details, dict):
                naming_details = ctx["client"].fetch_rolimons_item_details() or {}
            bundle_ids = {str(i) for i in (getattr(ctx["client"], "bundle_ids", set()) or ())}
            naming_items = {}
            for result in named_results:
                item_id = str(result["get_id"])
                row = naming_details.get(item_id) or []
                naming_items[item_id] = {"id": item_id, "name": result.get("get_name"),
                                         "acronym": row[1] if len(row) > 1 else "",
                                         "is_bundle": item_id in bundle_ids}
            if any(not preferred_acronym(item) for item in naming_items.values()):
                naming_catalog = catalog
                if naming_catalog is None:
                    try:
                        naming_catalog = _routility_service().catalog()
                    except RoutilityUnavailable:
                        naming_catalog = {}
                naming_rows = (naming_catalog or {}).get("items", {})
                ranks = Counter()
                for result in named_results:
                    item_id = str(result["get_id"]);ranks[item_id] += 1
                    item = naming_items[item_id]
                    if preferred_acronym(item):
                        continue
                    acronym = preferred_acronym(item, naming_rows.get(item_id))
                    if acronym:
                        result["group_name"] = up_name({**item, "acronym": acronym}, ranks[item_id])
        if snapshot:
            for result in results:
                item_ids={str(i) for i in result.get("give_ids", [])}
                item_ids.add(str(result.get("get_id")))
                result_generation=deepcopy(generation)
                result_generation["pricing"]["effective_prices"]={
                    item_id:snapshot["prices"][item_id] for item_id in item_ids
                    if item_id in snapshot["prices"]}
                result["generation"]=result_generation
        dd_status = generation.get("drop_detection") or {}
        dd_err = (dd_status.get("reason")
                  if dd_status.get("state") in ("failed", "incomplete")
                  else None)
        return jsonify(wire({"results": results, "drop_detection_error": dd_err,
                             "generation": generation}))

    # ---- temporary debug export: everything the filters/exclusions removed ----
    def _build_export_text():
        ctx = _build_context()
        cfg = ctx["cfg"]
        client = ctx["client"]
        details = client.fetch_rolimons_item_details() or {}
        badge_snapshot = _item_badge_snapshot(ctx)
        by_ccid = {i["ccid"]: i for i in _gate_snapshot()}
        asset_from_ccid = getattr(ctx.get("bot"), "_ccid_asset", None) or {}

        def name_of(item_id):
            entry = details.get(str(item_id))
            return entry[0] if entry and len(entry) > 0 and entry[0] else str(item_id)

        def _ccid_name(c):
            asset = asset_from_ccid.get(c)
            return (by_ccid.get(c, {}).get("name")
                    or (name_of(asset) if asset is not None else None)
                    or str(c))

        def ccid_rows(ccids):
            rows = []
            for c in sorted(set(ccids)):  # snapshot: the bot thread parks into these sets mid-run
                inst = by_ccid.get(c) or {}
                name = inst.get("name") or _ccid_name(c)
                serial = inst.get("serial_number")
                rows.append(name + (f" - serial {serial}" if serial not in (None, "") else f" - {c}"))
            return rows or ["(none)"]

        def id_list(ids):
            if not ids:
                return "(blank = any)"
            return ", ".join(f"{name_of(i)} ({i})" for i in ids)

        def names_or_none(names):
            return list(names) or ["(none)"]

        fc = cfg.get("finders", {}).get("combo", {})
        fu = cfg.get("finders", {}).get("upgrade", {})

        def on_off(v):
            return "On" if v else "Off"

        def ccid_names(ids):
            joined = ", ".join(_ccid_name(c) for c in ids)
            return joined or "(none)"

        lines = [
            "=== Hard-excluded copies (this session) ===",
            *ccid_rows(state.session_hard_ccids),
            "",
            "=== Upgrade-excluded items (this session) ===",
            *ccid_rows(state.session_upgrade_ccids),
            "",
            "=== Drop-detection drops (most recent generation) ===",
            *([f"Last generation: SKIPPED ({dd_skip})"]
              if (dd_skip := getattr(drop_detection, "last_skip_reason", None)) else []),
            *names_or_none(getattr(client, "last_gen_drops", [])),
            "",
            "=== Bundles excluded by filter (most recent generation) ===",
            *names_or_none(getattr(client, "last_gen_bundles", [])),
            "",
            "=== Downgrade filters (config) ===",
            f"Exclude bundles: {on_off(fc.get('exclude_bundles', True))}",
            f"Max item value: {fc.get('max_item_value') or '(no cap)'}",
            f"Include RAP-only items: {on_off(fc.get('include_unassigned_demand', False))}",
            f"Blacklisted ids: {id_list(fc.get('blacklisted_ids'))}",
            f"Whitelisted ids: {id_list(fc.get('whitelisted_ids'))}",
            "",
            "=== Upgrade filters (config) ===",
            f"Exclude bundles: {on_off(fu.get('exclude_bundles', True))}",
            f"Max target value: {fu.get('max_target_value', '(unset)')}",
            f"Max item %: {fu.get('max_item_percentage', '(unset)')}",
            f"Include on-hold items: {on_off(fu.get('include_on_hold', False))}",
            f"Included RAP items: {on_off(fu.get('include_unassigned_demand', False))}",
            f"Blacklisted ids (never upgrade TO): {id_list(fu.get('blacklisted_ids'))}",
            f"Whitelisted ids (only upgrade TO): {id_list(fu.get('whitelisted_ids'))}",
            f"Blacklisted ccids: {ccid_names(fu.get('blacklisted_ccids', []))}",
            f"Whitelisted ccids (ignore on-hold): {ccid_names(fu.get('whitelisted_ccids', []))}",
        ]
        for label, section in (("Rolimons", "drop_detection"), ("RoUtility", "routility_drop_detection")):
            dd = cfg.get(section) or {}
            exceptions = dd.get("drop_whitelist")
            lines.extend([
                "",
                f"=== {label} drop detection ===",
                f"Enabled: {on_off(dd.get('enabled', False))}",
                f"Excluded from drop checks: {id_list(exceptions) if exceptions else '(none)'}",
                f"Max value threshold: {dd.get('max_value_threshold', 100000)}",
            ])
        text = "\n".join(str(x) for x in lines)
        return text

    @app.get("/api/export/drops")
    def export_drops():
        return Response(_build_export_text(), mimetype="text/plain",
                        headers={"Content-Disposition": "attachment; filename=drops_excluded.txt"})

    @app.post("/api/export/save")
    def export_save():
        ctx = _build_context()
        out_dir = state.store_path("exports")
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, "drops_excluded.txt")
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(_build_export_text())
            for old in glob.glob(os.path.join(out_dir, "drops_excluded_*.txt")):
                try:
                    os.remove(old)
                except OSError:
                    pass
        except OSError as e:
            _log_line(f"[export] FAILED to write {path}: {e}")
            return jsonify({"error": str(e)}), 500
        _log_line(f"[export] wrote {path}")
        return jsonify({"ok": True, "path": path})

    # ---- users preview ----
    def match_list(bot, users, groups, *, partial, cached=False):
        """Only the fields used by the Users tab. No network reads on a poll."""
        def items(side):
            return [{"id": str(aid), "name": bot.item_names_cache.get(str(aid)) or bot._item_name(aid)}
                    for aid in side]
        names = {name for row in users for name in row["trade_types"]}
        trades = {g["name"]: {"type": g["name"], "offer": items(g.get("offer", {})),
                              "required": items(g.get("require", {}))}
                  for g in groups if g["name"] in names}
        if not partial:
            users = [dict(row, rank=i, avatar=bot._avatars.get(str(row["user_id"])))
                     for i, row in enumerate(users, 1)]
        return jsonify(preview=users, partial=partial, cached=cached, trades_by_name=trades,
                       preview_truncated=False)

    @app.post("/api/users/cached")
    def cached_users():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or type(body.get("revision")) is not int:
            return jsonify(error="Queue revision required"), 400
        # Constructing a new client can refresh credentials. Only use the
        # existing context, and never hold the send lock during matching.
        with _lock:
            bot = _ctx.get("bot")
            if not bot or bot._status["running"]:
                return jsonify(error="Preview unavailable"), 409
            filters = deepcopy(bot.cfg["filters"])
            snapshot = state.queue_snapshot()
        if snapshot["revision"] != body["revision"]:
            return jsonify(error="Queue changed"), 409
        groups = _queue_to_groups(snapshot["queue"])
        try:
            users = bot.cached_preview(groups, filters)
        except (ValueError, KeyError, OSError, TypeError):
            users = []
        if (bot is not _ctx.get("bot") or bot._status["running"] or filters != bot.cfg.get("filters")
                or snapshot["revision"] != state.queue_snapshot()["revision"]):
            return jsonify(error="Preview changed"), 409
        return match_list(bot, users, groups, partial=True, cached=True)

    @app.get("/api/users/preview")
    def users_preview():
        compact = request.args.get("compact") == "1" or request.headers.get("X-Preview-Format") == "compact"
        ctx = _build_context()
        bot = ctx["bot"]
        with _lock:
            if isinstance(bot, TradeBotService):
                priority, partial = bot.preview_snapshot()
            else:
                priority, partial = getattr(bot, "last_user_priority", None), False
            if priority is None:
                return jsonify({"error": "no preview yet: load the wizard queue and run a generation", "preview": []}), 400
            if partial or request.headers.get("X-Match-List") == "1":
                return match_list(bot, priority, state.load_trade_groups(), partial=partial)
            if not priority:
                return jsonify({"preview": [], "preview_truncated": False})
            users = deepcopy(priority)
            groups = {g["name"]: g for g in state.load_trade_groups()}
            pricing = getattr(bot, "_pricing_context_by_group", {})
        client = ctx["client"]
        details = client.fetch_rolimons_item_details() or {}
        badge_snapshot = _item_badge_snapshot(ctx, rolimons_details=details)
        try:
            with open(state.store_path("item_names_cache.json"), encoding="utf-8") as fh:
                names_cache = json.load(fh)
        except (OSError, ValueError):
            names_cache = {}
        # mtime-memoized loader - same path the catalog routes use
        images_cache = ccid_gate.load_images_cache()

        def item_rows(assets):
            rows = []
            for aid, qty in (assets or {}).items():
                aid = str(aid)
                det = details.get(aid) or []
                raw_value = (det[3] if len(det) > 3
                             and isinstance(det[3], (int, float)) else None)
                rap = (det[2] if len(det) > 2
                       and isinstance(det[2], (int, float)) else None)
                rows.append({
                    "id": aid, "qty": qty,
                    "name": names_cache.get(aid) or (det[0] if det else None) or aid,
                    "image": ccid_gate.image_url(images_cache.get(aid)),
                    "value": raw_value,
                    "rap": rap,
                    "demand": det[5] if len(det) > 5 else None,
                    "effective_value": (rap if raw_value == -1 else raw_value),
                    "is_rap_only": (raw_value == -1),
                    "badges": list(badge_snapshot["items"].get(aid, [])),
                })
            return rows

        avatars = dict(getattr(bot, "_avatars", {}) or {})
        initial = users[:12] if compact else users
        missing = [u["user_id"] for u in initial if str(u["user_id"]) not in avatars]
        for offset in range(0, len(missing), 100):
            avatars.update(client.fetch_user_thumbnails(missing[offset:offset + 100]) or {})
        trade_cache = {}
        for rank, u in enumerate(users, 1):
            u["rank"] = rank
            u["avatar"] = avatars.get(str(u["user_id"]))
            u["trades"] = []
            for tname in u["trade_types"]:
                if tname in trade_cache:
                    u["trades"].append(trade_cache[tname])
                    continue
                g = groups.get(tname)
                if not g:
                    continue
                offer = item_rows(g.get("offer", {}))
                req = item_rows(g.get("require", {}))
                offer_robux = g.get("offer_robux")
                if offer_robux is None:
                    offer_robux = g.get("offering_robux") or 0
                req_robux = g.get("require_robux")
                if req_robux is None:
                    req_robux = g.get("required_robux") or 0
                offer_val = sum((r["value"] or 0) * r["qty"] for r in offer) + offer_robux
                req_val = (sum((r["value"] or 0) * r["qty"] for r in req) + req_robux)
                trade_cache[tname] = {
                    "type": tname,
                    "offer": offer, "required": req,
                    "offering_robux": offer_robux,
                    "required_robux": req_robux,
                    "offer_value": offer_val,
                    "required_value": req_val,
                    "profit": req_val - offer_val,
                    "pricing": deepcopy(pricing.get(tname)),
                }
                u["trades"].append(trade_cache[tname])
            if compact:
                u.pop("trades")
        result = {"preview": users, "preview_truncated": False, "item_badges": badge_snapshot["items"]}
        if compact:
            result["trades_by_name"] = trade_cache
        return jsonify(result)

    @app.get("/api/users/avatars")
    def users_avatars():
        raw = request.args.get("ids", "")
        ids = raw.split(",") if raw else []
        if not 1 <= len(ids) <= 12 or any(not re.fullmatch(r"[1-9][0-9]{0,23}", item_id) for item_id in ids):
            return jsonify({"error": "Choose between 1 and 12 user IDs"}), 400
        ctx = _build_context()
        priority = getattr(ctx["bot"], "last_user_priority", None) or []
        allowed = {str(row["user_id"]) for row in priority}
        if any(item_id not in allowed for item_id in ids):
            return jsonify({"error": "User is not in the prepared run"}), 400
        return jsonify({"avatars": ctx["client"].fetch_user_thumbnails(ids) or {}})



    # ---- queue ----
    def remember_staged_workspace():
        # Staging must be recoverable even if the window closes before the
        # browser's debounced setup save runs. Never persist a prepared worker.
        bot = _ctx.get("bot")
        if isinstance(bot, TradeBotService):
            bot.invalidate_idle_preview()
        try:
            with workspace.lock:
                saved = current_workspace() or workspace.normalize({'step': 4}, _setup_data)
                snapshot = state.queue_snapshot()
                saved['queue'] = workspace.trades(snapshot['contributions'] or snapshot['queue'])
                staged_ids = {row.get('contributionId') for row in saved['queue'] if row.get('contributionId')}
                saved['results'] = [row for row in saved['results'] if row.get('contributionId') not in staged_ids]
                if saved['queue']:
                    saved['step'] = 4
                workspace.save(saved, core_config.ensure_ready().get('app', {}).get('user_id'))
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            _log_line('[workspace] could not save staged trades for next launch')

    @app.get("/api/queue")
    def queue_list():
        return jsonify(state.queue_snapshot())

    @app.post("/api/queue")
    def queue_replace():
        body = request.get_json(silent=True) or {}
        entries = body.get("contributions", body.get("queue"))
        if not isinstance(entries, list):
            return jsonify({"error": "queue contributions must be a list"}), 400
        if "revision" in body and type(body["revision"]) is not int:
            return jsonify({"error": "revision must be an integer"}), 400
        if "contributions" not in body:
            state.save_queue(entries)
            remember_staged_workspace()
            return jsonify({"ok": True})
        try:
            snapshot = state.replace_queue_contributions(entries, body.get("revision"))
        except (TypeError, ValueError, KeyError) as exc:
            return jsonify({"error": f"invalid queue recipe: {exc}"}), 400
        if snapshot is None:
            return jsonify({"error": "queue changed; reload before staging"}), 409
        remember_staged_workspace()
        return jsonify({"ok": True, **snapshot})

    # ---- send control ----

    @app.post("/api/send/prepare")
    def send_prepare():
        if not isinstance(request.get_json(silent=True), dict):
            return jsonify({"error": "Preparation options must be an object"}), 400
        ctx = _build_context()
        bot = ctx["bot"]
        with _lock:
            status = bot.status()
            if status.get("running"):
                if not status.get("awaiting_review"):
                    return jsonify({"error": "A run is already active. Stop it before preparing again."}), 409
                try:
                    bot.cancel_preparation()
                except RuntimeError as exc:
                    return jsonify({"error": str(exc)}), 409
            entries = state.load_queue()
            if not entries:
                return jsonify({"error": "Queue trades in Review before preparing."}), 400
            pricing_context = {}
            groups = _queue_to_groups(entries, pricing_context)
            state.save_trade_groups(groups)
            try:
                signature = _send_preparation_signature(ctx)
            except (OSError, ValueError):
                return jsonify({"error": "Could not read run settings. Retry preparation."}), 409
            bot.start(
                wait_for_review=True,
                prepared_guard=lambda: _send_preparation_signature(ctx) == signature,
                prepare=lambda: _prepare_send_pricing(ctx, groups, pricing_context, bot._stop_event.is_set),
            )
        _log_line(f"[prepare] gathering matches for {len(groups)} trade group(s); sending requires Start")
        return jsonify({"ok": True, "groups": len(groups)})

    @app.post("/api/send/start")
    def send_start():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"error": "Send options must be an object"}), 400
        ctx = _build_context()
        bot = ctx["bot"]
        with _lock:
            # the running check lives INSIDE the lock: two rapid Starts
            # otherwise both pass and the loser eats an uncaught RuntimeError
            status = bot.status()
            if "preparation_id" in body and not (
                    status.get("running") and status.get("can_start")
                    and status.get("preparation_id") and body["preparation_id"] == status["preparation_id"]):
                return jsonify({"error": "Preparation ended or changed. Check the current run."}), 409
            if status.get("awaiting_review") or "preparation_id" in body:
                if body.get("dry_run") or body.get("max_trades_sent") is not None:
                    return jsonify({"error": "Prepared runs use the reviewed settings. Change the run cap in the UI, or stop before a dry run."}), 409
                try:
                    bot.resume_prepared()
                except (RuntimeError, OSError, ValueError) as exc:
                    return jsonify({"error": str(exc)}), 409
                return jsonify({"ok": True, "prepared": True})
            if status["running"]:
                return jsonify({"error": "already running"}), 409
            queue_entries = state.load_queue()
            pricing_context = {}
            groups = _queue_to_groups(queue_entries, pricing_context)
            state.save_trade_groups(groups)
            bot.start(
                max_trades_sent=body.get("max_trades_sent"),
                dry_run=bool(body.get("dry_run", False)),
                prepare=lambda: _prepare_send_pricing(ctx, groups, pricing_context, bot._stop_event.is_set),
            )
        _log_line(f"[send] queued {len(groups)} trade group(s) from the wizard queue")
        return jsonify({"ok": True, "groups": len(groups)})

    @app.post("/api/send/cancel-preparation")
    def send_cancel_preparation():
        with _lock:
            bot = _build_context()["bot"]
            status = bot.status()
            if status.get("running"):
                if not status.get("awaiting_review"):
                    return jsonify({"error": "Stop the active run before editing trades"}), 409
                try:
                    bot.cancel_preparation()
                except RuntimeError as exc:
                    return jsonify({"error": str(exc)}), 409
        return jsonify({"ok": True})

    @app.post("/api/send/stop")
    def send_stop():
        _build_context()["bot"].stop()
        return jsonify({"ok": True})

    @app.post("/api/send/hold-warning")
    def send_hold_warning():
        body = request.get_json() or {}
        ok = _build_context()["bot"].resolve_modal(body.get("answer"))
        return jsonify({"ok": ok})

    @app.post("/api/sent-trades/clear")
    def sent_trades_clear():
        ctx = _build_context()
        try:
            ctx["bot"].clear_sent_history()
        except RuntimeError as exc:
            return jsonify({"error": str(exc)}), 409
        except OSError:
            _log_line("[send] could not clear sent history")
            return jsonify({"error": "Could not delete sent history. Please try again."}), 500
        _log_line("[send] sent_trades.json cleared")
        return jsonify({"ok": True})

    # ---- setup save files (data\saves) ----
    @app.get("/api/saves")
    def saves_list():
        d = state.store_path("saves")
        out = []
        try:
            for f in sorted(os.listdir(d)):
                if not f.endswith(".json"):
                    continue
                try:
                    with open(os.path.join(d, f), "r", encoding="utf-8") as fh:
                        data = json.load(fh)
                except (OSError, ValueError):
                    data = {}
                out.append({"name": f[:-5],
                            "generated": data.get("generated", 0),
                            "created": data.get("created", 0)})
        except OSError:
            pass
        return jsonify({"saves": out})

    @app.get("/api/saves/<name>")
    def saves_get(name):
        path = state.store_path(os.path.join("saves", _safe_name(name) + ".json"))
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return jsonify({"error": "save not found"}), 404
        if not isinstance(data, dict):
            return jsonify({"error": "save not found"}), 404
        try:
            filtered = _setup_data(data)
        except ValueError:
            return jsonify({"error": "unsupported or invalid save"}), 422
        if filtered != data:
            filtered["compatibility_notice"] = (
                "Unsupported legacy setup fields were ignored. "
                "Session exclusions and hold choices are never restored.")
        return jsonify(filtered)

    @app.post("/api/saves")
    def saves_write():
        body = request.get_json(silent=True) or {}
        name = _safe_name(body.get("name", ""))
        data = body.get("data")
        if not name or not isinstance(data, dict):
            return jsonify({"error": "name and data required"}), 400
        d = state.store_path("saves")
        os.makedirs(d, exist_ok=True)
        try:
            data = _setup_data(data)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        data.setdefault("version", 1)
        with open(os.path.join(d, name + ".json"), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return jsonify({"ok": True})

    @app.post("/api/saves/rename")
    def saves_rename():
        body = request.get_json(silent=True) or {}
        src, dst = _safe_name(body.get("from", "")), _safe_name(body.get("to", ""))
        if not src or not dst:
            return jsonify({"error": "from/to required"}), 400
        d = state.store_path("saves")
        src_p, dst_p = os.path.join(d, src + ".json"), os.path.join(d, dst + ".json")
        if src != dst and os.path.exists(dst_p):
            return jsonify({"error": f'a save named "{dst}" already exists'}), 409
        try:
            os.replace(src_p, dst_p)
        except OSError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"ok": True})

    @app.delete("/api/saves/<name>")
    def saves_delete(name):
        try:
            os.remove(state.store_path(os.path.join("saves", _safe_name(name) + ".json")))
        except OSError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"ok": True})

    @app.get("/api/send/status")
    def send_status():
        return jsonify(_build_context()["bot"].status())

    @app.get("/api/send/jobs")
    def send_jobs():
        return jsonify(_build_context()["bot"].jobs_snapshot())

    @app.get("/api/send/recipes")
    def send_recipes():
        return jsonify(_build_context()["bot"].recipes_snapshot())

    @app.get("/api/log")
    def log_tail():
        n = request.args.get("n", default=200, type=int)
        start = request.args.get("start", default=None, type=int)
        lines = _ctx.get("log")
        if lines is None:
            return jsonify({"lines": [], "total": 0})
        if isinstance(lines, _LogBuffer):
            if start is not None:
                tail, real_start = lines.from_index(start)
                return jsonify({"lines": tail, "total": len(lines),
                                "start": real_start})
            return jsonify({"lines": lines.tail(n), "total": len(lines)})
        # plain-list stub (tests): absolute indices coincide with list indices
        if start is not None:
            return jsonify({"lines": lines[start:], "total": len(lines),
                            "start": start})
        return jsonify({"lines": lines[-n:] if n > 0 else [],
                        "total": len(lines)})

    # ---- image proxy: disk-cached CDN bytes (thumbnails send no CORS) ----
    @app.get("/api/img")
    def img_proxy():
        u = request.args.get("u", "")
        if not imgcache.allowed(u):
            return ("bad url", 400)
        p = imgcache.get(u)
        if not p:
            return ("", 502)
        resp = send_file(p, mimetype=imgcache.mimetype(p))
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    @app.post("/api/img/warm")
    def img_warm():
        """Pre-fill the disk cache for urls the page is about to render -
        the pool outruns the browser's 6-connection cap."""
        urls = (request.get_json(silent=True) or {}).get("urls") or []
        imgcache.warm(urls[:512])
        return ("", 204)

    # ---- credential sync (Chrome extension beacon) ----
    @app.get("/api/ping")
    def ping():
        return jsonify({"ok": True})

    @app.post("/api/credentials-sync")
    def credentials_sync():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"error": "body must be a JSON object"}), 400
        with _lock:
            ctx = _build_context()
            cfg = ctx["cfg"]
            updated = []
            # merge ONLY non-empty values; opt_secret / roblox_cloud_api_key are
            # manual-forever and are never read or written here. Degraded
            # values (truncated cookie, short JWT, junk id) are ignored so
            # they can never clobber good stored credentials.
            mapping = {
                "roblox_cookie": ("credentials", "roblox_cookie"),
                "roli_data": ("rolimons", "roli_data"),
                "roli_verification": ("rolimons", "roli_verification"),
            }
            for field, (section, key) in mapping.items():
                value = body.get(field)
                if not (isinstance(value, str) and value.strip()):
                    continue
                value = value.strip()
                if key == "roblox_cookie" and not core_config.looks_like_cookie(value):
                    continue
                if key == "roli_verification" and not core_config.looks_like_jwt(value):
                    continue
                if cfg[section].get(key) != value:
                    cfg[section][key] = value
                    updated.append(key)
            raw_uid = body.get("user_id")
            if raw_uid not in (None, ""):
                try:
                    int(raw_uid)
                except (TypeError, ValueError):
                    return jsonify({"error": "user_id must be an integer"}), 400
                # Junk-but-numeric ids (< 1000) are ignored, not stored.
                user_id = core_config.sane_player_id(raw_uid)
                if user_id is not None:
                    if cfg.get("app", {}).get("user_id") != user_id:
                        cfg.setdefault("app", {})["user_id"] = user_id
                        updated.append("user_id")
            if updated:
                core_config.save_config(cfg)
        return jsonify({"ok": True, "updated": updated})

    @app.after_request
    def _slow_req_log(resp):
        t0 = getattr(g, "_req_t0", None)
        if t0 is not None:
            ms = (time.perf_counter() - t0) * 1000
            if ms >= 250:  # slow requests only - /api/img hits would flood the log
                print(f"[req] {request.method} {request.path} -> "
                      f"{resp.status_code} in {ms:.0f}ms")
        resp.headers.setdefault("Cache-Control", "no-store")
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        # Later-registered hooks run first. Keep the offline webview's stricter policy.
        policy = resp.headers.get("Content-Security-Policy", "form-action 'self'")
        resp.headers["Content-Security-Policy"] = policy + "; frame-ancestors 'none'; base-uri 'self'"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    def _warm_context():
        # First request otherwise pays: client build (CSRF round-trip) +
        # the ~400ms Rolimons item-details fetch. Failures are silent -
        # the real request retries and reports the error itself.
        try:
            _build_context()["client"].fetch_rolimons_item_details()
        except Exception:
            pass
    if warm_context:
        threading.Thread(target=_warm_context, daemon=True).start()

    return app


if __name__ == "__main__":
    create_app(warm_context=True).run(port=5000, debug=False, use_reloader=False)
