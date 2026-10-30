"""WebUI server for Unified App - Flask routes behind the pywebview window.

Route groups mirror the wizard steps:
  config | gate (CCID exclusion) | combo/upgrade generation |
  trade-group CRUD | queue CRUD | send control + log tail.
"""
import json
import os
import re
import glob
import time
import threading
from collections import Counter

from flask import Flask, g, jsonify, request, render_template, Response, make_response, send_file

from core import config as core_config
from core import state
from gate import ccid_gate
from finders import combo_finder, drop_detection, upgrade_finder
from core.naming import down_name
from core import imgcache
from executor.trade_bot import TradeBotService

_lock = threading.Lock()
# Guards _last_gate_instances: gate_fetch rebuilds it while upgrade_generate,
# gate_toggle and the export read it on other Flask threads.
_gate_lock = threading.Lock()


def _queue_to_groups(entries):
    """Bridge wizard queue -> executor trade groups (name|offer|require schema).

    downgrade: offer = the anchor copy, require = the received combo pieces.
    upgrade:   offer = given items (+ robux), require = the upgraded-to item.
    custom:    payload carries offer/require/offer_robux directly (popup-built).
    Duplicate combo ids are folded into quantities via Counter.
    """
    groups = []
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        name = str(e.get("group_name") or "trade")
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


def _setup_data(data):
    """Allowlisted fields of a setup save; anything else (injected session
    ccids, hold flags, unknown keys) is dropped on write and on read."""
    return {k: data[k] for k in ("version", "created", "assets", "combo_targets",
                                 "combo_targets_by_item", "selected",
                                 "ran_upgrades", "generated") if k in data}


_CALLBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")
_MUTATING_METHODS = ("POST", "PUT", "PATCH", "DELETE")
_FOREIGN_ORIGINS = ("null", "file://")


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


def _origin_allowed(origin):
    """A mutating request must come from this same localhost app. Browsers
    always attach Origin to cross-site writes; sandboxed iframes and data:
    pages send the literal 'null' - both are rejected."""
    origin = (origin or "").strip().lower()
    if not origin or origin in _FOREIGN_ORIGINS:
        return False
    from urllib.parse import urlparse
    parts = urlparse(origin)
    if parts.scheme not in ("http", "https"):
        return False
    return _host_only(parts.netloc) in _CALLBACK_HOSTS


def create_app(*, warm_context=False):
    app = Flask(__name__)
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
        if request.method in _MUTATING_METHODS:
            if (request.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site":
                return jsonify({"error": "cross-site request blocked"}), 403
            origin = request.headers.get("Origin")
            if origin is not None and not _origin_allowed(origin):
                return jsonify({"error": "cross-site request blocked"}), 403
        return None

    @app.get("/")
    def index():
        theme = _build_context()["cfg"].get("app", {}).get("theme")
        if theme not in ("light", "dark"):
            theme = "dark"
        resp = make_response(render_template("index.html", theme=theme))
        resp.headers["Cache-Control"] = "no-store"
        return resp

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
        with _lock:
            ctx = _build_context()
            cfg = ctx["cfg"]
            cred_changed = False
            for section in ("trading_limits", "delays", "filters", "finders",
                            "app", "drop_detection"):
                if section in body:
                    cfg[section].update(body[section])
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
        # on-hold copies start hard-excluded (clock badge on the card) unless
        # the user explicitly re-included them by un-Xing earlier this session
        for inst in instances:
            if inst["is_on_hold"] and inst["ccid"] not in state.session_hold_included:
                state.session_hard_ccids.add(inst["ccid"])
        for inst in instances:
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
        body = request.get_json()
        scope = body.get("scope", "hard")
        excluded = bool(body["excluded"])
        ccids = body.get("ccids") or [body.get("ccid")]
        held = {i["ccid"] for i in _gate_snapshot() if i.get("is_on_hold")}
        for ccid in ccids:
            if not ccid:
                continue
            ccid = str(ccid)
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
        return jsonify({"ok": True})

    # ---- finders ----
    @app.post("/api/combo/generate")
    def combo_generate():
        body = request.get_json()
        anchor_id = body.get("anchor_asset_id")
        if not anchor_id:
            return jsonify({"error": "no anchor item selected"}), 400
        anchor_id = int(anchor_id)
        ctx = _build_context()
        details = ctx["client"].fetch_rolimons_item_details() or {}
        if not details:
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
                      "drop_detection": {}}
        dd = ctx["cfg"].get("drop_detection") or cfg_combo.get("drop_detection") or {}
        filtered = drop_detection.apply_drop_detection(
            items=pool, dd_config=dd,
            already_blacklisted=set(cfg_combo.get("blacklisted_ids") or []),
            status=generation["drop_detection"])
        client.last_gen_drops = sorted(
            pool[k]["name"] for k in set(pool) - set(filtered) if k in pool)
        pool = filtered
        # Receive-side candidates: EVERY valued Rolimons item (values sit in
        # ~500/1000 steps so exact-sum targets hit). No RAP substitution.
        # Original Downgrade Maker parity: demand -1 items excluded unless
        # include_unassigned_demand is set.
        meta = {v["id"]: v for v in pool.values()}
        include_unassigned = bool(cfg_combo.get("include_unassigned_demand", False))
        items = [
            {"id": v["id"], "name": v["name"], "acronym": v.get("acronym") or "",
             "value_typed": v["value"], "is_bundle": bool(v.get("is_bundle"))}
            for v in pool.values()
            if v.get("is_valued")
            and (include_unassigned or v.get("demand", -1) != -1)
        ]
        if not items:
            return jsonify({"error": "Rolimons returned no valued items"}), 502
        targets_raw = body.get("targets") or {}
        targets = {}
        for size in (2, 3, 4):
            raw = str(targets_raw.get(str(size), "")).strip()
            targets[size] = int(raw) if raw.isdigit() else None
        # Safety net: a numeric value saved as text (e.g. "70000") must never
        # reach the finder - int > str raises TypeError and kills generation.
        max_item_value = cfg_combo.get("max_item_value")
        if isinstance(max_item_value, str) and max_item_value.strip().isdigit():
            max_item_value = int(max_item_value.strip())
        raw_results = combo_finder.generate_combos(
            items,
            targets,
            blacklisted_ids=cfg_combo.get("blacklisted_ids"),
            whitelisted_ids=cfg_combo.get("whitelisted_ids"),
            exclude_bundles=exclude_bundles,
            max_item_value=max_item_value,
        )
        entry = details.get(str(anchor_id)) or []
        a_name = entry[0] if (len(entry) > 0 and entry[0]) else f"ID:{anchor_id}"
        a_acr = (entry[1] if len(entry) > 1 else "") or ""
        # Anchor's Rolimons Value (idx3) drives the review row's Overpay math;
        # unvalued anchors (value -1, e.g. projected/RAP-only) fall back to RAP (idx2).
        a_val = entry[3] if (len(entry) > 3 and isinstance(entry[3], int)
                             and entry[3] >= 0) else None
        if a_val is None:
            a_val = entry[2] if (len(entry) > 2 and isinstance(entry[2], int)
                                 and entry[2] >= 0) else None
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
                "avg_demand": round(sum(demands) / len(demands)) if demands else -1,
                "generation": generation,
            })
        dd_status = generation["drop_detection"]
        dd_err = (dd_status.get("reason")
                  if dd_status.get("state") in ("failed", "incomplete")
                  else None)
        return jsonify({"results": results, "drop_detection_error": dd_err,
                        "generation": generation})

    # ---- catalog search (custom-trade popup: item picker) ----
    def _catalog_pool():
        """Flat {asset_id: item_details} via the live client (cached in-client)."""
        client = _build_context()["client"]
        values = getattr(client, "rolimons_item_values", None)
        if not values:
            values = client.fetch_rolimons_item_details()
        return upgrade_finder.build_rolimons_pool(values, exclude_bundles=False)

    def _catalog_row(pool, images, item_id):
        info = pool.get(item_id) or {}
        return {
            "id": item_id,
            "name": info.get("name") or ("ID:" + str(item_id)),
            "acronym": info.get("acronym") or "",
            "value": info.get("value") or 0,
            "rap": info.get("rap") or 0,
            "image_url": ccid_gate.image_url(images.get(str(item_id))),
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
            got = client.fetch_thumbnails(missing) or {}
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

    @app.get("/api/catalog/search")
    def catalog_search():
        q = (request.args.get("q") or "").strip().lower()
        try:
            limit = max(1, min(50, int(request.args.get("limit", 21))))
        except (TypeError, ValueError):
            limit = 21
        try:
            pool = _catalog_pool()
        except Exception as e:
            return jsonify({"error": f"catalog unavailable ({e})"}), 502
        images = ccid_gate._load_images_cache()
        rows = []
        for item_id, info in pool.items():
            name = str(info.get("name") or "")
            acr = str(info.get("acronym") or "")
            if q and q not in name.lower() and q not in acr.lower() and q not in str(item_id):
                continue
            rows.append(_catalog_row(pool, images, item_id))
            if len(rows) >= limit:
                break
        _catalog_fill_images(rows, images)
        return jsonify({"rows": rows})

    @app.post("/api/catalog/lookup")
    def catalog_lookup():
        body = request.get_json(silent=True) or {}
        try:
            pool = _catalog_pool()
        except Exception as e:
            return jsonify({"error": f"catalog unavailable ({e})"}), 502
        images = ccid_gate._load_images_cache()
        rows = []
        for raw in body.get("ids") or []:
            try:
                iid = int(raw)
            except (TypeError, ValueError):
                continue
            rows.append(_catalog_row(pool, images, iid))
        _catalog_fill_images(rows, images)
        return jsonify({"rows": rows})

    @app.post("/api/upgrade/generate")
    def upgrade_generate():
        body = request.get_json()
        try:
            user_id = int(body["user_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "user_id must be an integer"}), 400
        ctx = _build_context()
        ucfg = dict(ctx["cfg"]["finders"]["upgrade"])
        # drop detection is a shared top-level block now (legacy finder-level kept as fallback)
        ucfg["drop_detection"] = (ctx["cfg"].get("drop_detection")
                                  or ucfg.get("drop_detection") or {})
        # explicit upgrade exclusions PLUS held copies not explicitly re-included
        held = {i["ccid"] for i in _gate_snapshot() if i.get("is_on_hold")}
        excluded = (set(state.session_upgrade_ccids)
                    | (held - state.session_upgrade_hold_included))
        generation = {}
        results = upgrade_finder.generate_upgrades(
            ctx["client"], ucfg, user_id, excluded_ccids=excluded,
            value_overrides=body.get("value_overrides"), generation=generation)
        dd_status = generation.get("drop_detection") or {}
        dd_err = (dd_status.get("reason")
                  if dd_status.get("state") in ("failed", "incomplete")
                  else None)
        return jsonify({"results": results, "drop_detection_error": dd_err,
                        "generation": generation})

    # ---- temporary debug export: everything the filters/exclusions removed ----
    def _build_export_text():
        ctx = _build_context()
        cfg = ctx["cfg"]
        client = ctx["client"]
        details = client.fetch_rolimons_item_details() or {}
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
        dd = cfg.get("drop_detection") or {}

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
            "",
            "=== Drop detection (shared config) ===",
            f"Enabled: {on_off(dd.get('enabled', False))}",
            *([f"Last generation: SKIPPED ({dd_skip})"]
              if (dd_skip := getattr(drop_detection, "last_skip_reason", None)) else []),
            f"Whitelist (item ids): {id_list(dd.get('drop_whitelist'))}",
            f"Max value threshold: {dd.get('max_value_threshold', '(unset)')}",
        ]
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
    @app.get("/api/users/preview")
    def users_preview():
        ctx = _build_context()
        bot = ctx["bot"]
        users = list(getattr(bot, "last_user_priority", None) or [])[:100]
        if not users:
            return jsonify({"error": "no preview yet: load the wizard queue and run a generation", "preview": []}), 400
        groups = {g["name"]: g for g in state.load_trade_groups()}
        client = ctx["client"]
        details = client.fetch_rolimons_item_details() or {}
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
                    "effective_value": (rap if raw_value == -1 else raw_value),
                    "is_rap_only": (raw_value == -1),
                })
            return rows

        avatars = client.fetch_user_thumbnails([u["user_id"] for u in users]) or {}
        for rank, u in enumerate(users, 1):
            u["rank"] = rank
            u["avatar"] = avatars.get(str(u["user_id"]))
            u["trades"] = []
            for tname in u["trade_types"]:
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
                offer_val = sum((r["effective_value"] or 0) * r["qty"] for r in offer) + offer_robux
                req_val = (sum((r["effective_value"] or 0) * r["qty"] for r in req) + req_robux)
                u["trades"].append({
                    "type": tname,
                    "offer": offer, "required": req,
                    "offering_robux": offer_robux,
                    "required_robux": req_robux,
                    "offer_value": offer_val,
                    "required_value": req_val,
                    "profit": req_val - offer_val,
                })
        return jsonify({"preview": users})

    # ---- queue ----
    @app.get("/api/queue")
    def queue_list():
        return jsonify({"queue": state.load_queue()})

    @app.post("/api/queue")
    def queue_replace():
        body = request.get_json()
        entries = body.get("queue")
        if not isinstance(entries, list):
            return jsonify({"error": "queue must be a list"}), 400
        state.save_queue(entries)
        return jsonify({"ok": True})

    # ---- send control ----

    @app.post("/api/send/start")
    def send_start():
        body = request.get_json() or {}
        ctx = _build_context()
        bot = ctx["bot"]
        with _lock:
            # the running check lives INSIDE the lock: two rapid Starts
            # otherwise both pass and the loser eats an uncaught RuntimeError
            if bot.status()["running"]:
                return jsonify({"error": "already running"}), 409
            groups = _queue_to_groups(state.load_queue())
            state.save_trade_groups(groups)
        _log_line(f"[send] queued {len(groups)} trade group(s) from the wizard queue")
        # Warn-only sanity scan: UAID-shaped ids (>1e12) are usually instance
        # ids, not catalog item ids, and poison owner-gathering. Never auto-
        # remove. Known Rolimons bundle ids can also exceed 1e12 - exempt them.
        client = ctx["client"]
        if not getattr(client, "bundle_ids", None):
            try:
                client.fetch_rolimons_item_details()  # best-effort bundle lookup
            except Exception:
                pass
        bundle_ids = getattr(client, "bundle_ids", None) or set()
        suspicious = [
            f"'{g['name']}': id {i} ({'offer' if i in g['offer'] else 'require'})"
            for g in groups
            for i in set(g.get("offer", {})) | set(g.get("require", {}))
            if int(i) > 10**12 and str(i) not in bundle_ids
        ]
        if suspicious:
            _log_line(
                "[send] WARNING " + str(len(suspicious)) + " row(s) have UAID-shaped ids "
                "(instance ids, not catalog items - Rolimons will 404 these): " + "; ".join(suspicious))
        bot.start(
            max_trades_sent=body.get("max_trades_sent"),
            dry_run=bool(body.get("dry_run", False)),
        )
        return jsonify({"ok": True, "groups": len(groups)})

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
        if ctx["bot"].status().get("running"):
            return jsonify({"error": "cannot clear while a send is running"}), 409
        state.save_sent_trades({})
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
        filtered = _setup_data(data)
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
        data = _setup_data(data)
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
