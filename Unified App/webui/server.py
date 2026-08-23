"""WebUI server for Unified App - Flask routes behind the pywebview window.

Route groups mirror the wizard steps:
  config | gate (CCID exclusion) | combo/upgrade generation |
  trade-group CRUD | queue CRUD | send control + log tail.
"""
import threading

from flask import Flask, jsonify, request, render_template

from core import config as core_config
from core import state
from gate import ccid_gate
from finders import combo_finder, upgrade_finder
from executor.trade_bot import TradeBotService

_lock = threading.Lock()
_ctx = {}  # {"client": RobloxClient, "cfg": dict, "bot": TradeBotService}


def _cred_sig(cfg):
    """Credential fingerprint - rebuild the client when any of these change on disk."""
    cred, roli = cfg["credentials"], cfg["rolimons"]
    return (cred["roblox_cookie"], cred["opt_secret"], cred["roblox_cloud_api_key"],
            roli["roli_data"], roli["roli_verification"])


def _build_context(force=False):
    """Lazily construct client + bot service from the unified config.

    Re-reads config.json on every call; when the credential values changed
    (e.g. the extension pushed a rotated cookie) the client is rebuilt unless
    a send is currently running - no more restart-to-apply."""
    cfg = core_config.ensure_ready()
    sig = _cred_sig(cfg)
    if _ctx and not force:
        if _ctx.get("sig") == sig:
            return _ctx
        status = _ctx["bot"].status()
        if isinstance(status, dict) and status.get("running"):
            if not _ctx.get("_warned_swap"):
                _ctx["log"].append("[server] credentials changed on disk but a send is running; "
                                   "new cookie applies after it stops")
                _ctx["_warned_swap"] = True
            return _ctx
        # idle -> fall through and rebuild with fresh credentials
    from core.roblox_api import RobloxClient
    cred = cfg["credentials"]
    roli = cfg["rolimons"]
    client = RobloxClient(
        roblox_cookie=cred["roblox_cookie"],
        opt_secret=cred["opt_secret"],
        cloud_api_key=cred["roblox_cloud_api_key"],
        rolimons_roli_data=roli["roli_data"],
        rolimons_roli_verification=roli["roli_verification"],
    )
    log_lines = []
    bot = TradeBotService(client, cfg, log_fn=lambda msg: log_lines.append(str(msg)))
    _ctx.clear()
    _ctx.update({"client": client, "cfg": cfg, "bot": bot, "log": log_lines,
                 "sig": sig, "_warned_swap": False})
    return _ctx


def create_app():
    app = Flask(__name__)

    @app.get("/")
    def index():
        return render_template("index.html")

    # ---- config ----
    @app.get("/api/config")
    def get_config():
        ctx = _build_context()
        cfg = dict(ctx["cfg"])
        # never leak secrets to the UI wholesale; mask cookie values
        masked = core_config._deep_merge(core_config._DEFAULTS, {})
        masked.update({k: v for k, v in cfg.items() if k not in ("credentials", "rolimons")})
        masked["credentials"] = {k: ("•" * 8 if v else "") for k, v in cfg["credentials"].items()}
        masked["rolimons"] = {k: ("•" * 8 if v else "") for k, v in cfg["rolimons"].items()}
        masked["app"] = cfg.get("app", {})
        return jsonify(masked)

    @app.post("/api/config")
    def save_config():
        body = request.get_json(force=True)
        with _lock:
            ctx = _build_context()
            cfg = ctx["cfg"]
            for section in ("trading_limits", "delays", "filters", "finders", "discord", "app"):
                if section in body:
                    cfg[section].update(body[section])
            core_config.save_config(cfg)
        return jsonify({"ok": True})

    # ---- CCID exclusion gate ----
    @app.get("/api/gate")
    def gate_fetch():
        user_id = int(request.args["user_id"])
        try:
            ctx = _build_context()
            instances = ccid_gate.fetch_instances(ctx["client"], user_id)
        except Exception as e:
            return jsonify({"error": f"fetch failed: {e}"}), 502
        excluded = state.load_exclusions()
        for inst in instances:
            inst["excluded"] = inst["ccid"] in excluded
        return jsonify({"instances": instances})

    @app.post("/api/gate/exclusion")
    def gate_toggle():
        body = request.get_json(force=True)
        ccid_gate.set_excluded(body["ccid"], bool(body["excluded"]))
        return jsonify({"ok": True})

    # ---- finders ----
    @app.post("/api/combo/generate")
    def combo_generate():
        body = request.get_json(force=True)
        items = body.get("items") or []
        if not items:
            return jsonify({"error": "no items provided"}), 400
        ctx = _build_context()
        details = ctx["client"].fetch_rolimons_item_details() or {}
        for i in items:
            if str(i.get("value_typed", "")).strip() != "":
                continue  # explicit typed value wins over server fill
            entry = details.get(str(i.get("asset_id") or i.get("id")))
            filled = None
            if isinstance(entry, (list, tuple)):
                if len(entry) > 3 and isinstance(entry[3], int) and entry[3] >= 0:
                    filled = entry[3]
                elif len(entry) > 2 and isinstance(entry[2], int) and entry[2] >= 0:
                    filled = entry[2]  # RAP fallback when no Rolimons value
            i["value_typed"] = filled
        for i in items:
            if not i.get("id"):
                i["id"] = i.get("asset_id")  # finder reads item["id"]; page sends asset_id
        typed = [i for i in items if i.get("value_typed") is not None]
        if not typed:
            return jsonify({"error": "no item values available (Rolimons lookup failed?)"}), 400
        targets_raw = body.get("targets") or {}
        targets = {}
        for size in (2, 3, 4):
            raw = str(targets_raw.get(str(size), "")).strip()
            targets[size] = int(raw) if raw.isdigit() else None
        results = combo_finder.generate_combos(
            typed,
            targets,
            blacklisted_ids=body.get("blacklisted_ids"),
            whitelisted_ids=body.get("whitelisted_ids"),
            exclude_bundles=bool(body.get("exclude_bundles", True)),
            max_item_value=body.get("max_item_value"),
        )
        return jsonify({"results": results})

    @app.post("/api/upgrade/generate")
    def upgrade_generate():
        body = request.get_json(force=True)
        user_id = int(body["user_id"])
        ctx = _build_context()
        ucfg = ctx["cfg"]["finders"]["upgrade"]
        excluded = state.load_exclusions()
        results = upgrade_finder.generate_upgrades(
            ctx["client"], ucfg, user_id, excluded_ccids=excluded,
            value_overrides=body.get("value_overrides"))
        return jsonify({"results": results})

    # ---- trade groups (name|offer|require schema, local store) ----
    @app.get("/api/groups")
    def groups_list():
        return jsonify(state.load_trade_groups())

    @app.post("/api/groups")
    def groups_save_all():
        body = request.get_json(force=True)
        groups = body.get("groups")
        if not isinstance(groups, list):
            return jsonify({"error": "groups must be a list"}), 400
        state.save_trade_groups(groups)
        return jsonify({"ok": True})

    # ---- queue ----
    @app.get("/api/queue")
    def queue_list():
        return jsonify(state.load_queue())

    @app.post("/api/queue")
    def queue_replace():
        body = request.get_json(force=True)
        entries = body.get("queue")
        if not isinstance(entries, list):
            return jsonify({"error": "queue must be a list"}), 400
        state.save_queue(entries)
        return jsonify({"ok": True})

    # ---- send control ----
    @app.post("/api/send/start")
    def send_start():
        body = request.get_json(force=True) or {}
        ctx = _build_context()
        bot = ctx["bot"]
        if bot.status()["running"]:
            return jsonify({"error": "already running"}), 409
        bot.start(
            max_trades_sent=body.get("max_trades_sent"),
            dry_run=bool(body.get("dry_run", False)),
        )
        return jsonify({"ok": True})

    @app.post("/api/send/stop")
    def send_stop():
        _build_context()["bot"].stop()
        return jsonify({"ok": True})

    @app.get("/api/send/status")
    def send_status():
        return jsonify(_build_context()["bot"].status())

    @app.get("/api/log")
    def log_tail():
        n = request.args.get("n", default=200, type=int)
        lines = _ctx.get("log", [])
        return jsonify({"lines": lines[-n:]})

    # ---- credential sync (Chrome extension beacon) ----
    @app.get("/api/ping")
    def ping():
        return jsonify({"ok": True})

    @app.post("/api/credentials-sync")
    def credentials_sync():
        body = request.get_json(force=True, silent=True)
        if not isinstance(body, dict):
            return jsonify({"error": "body must be a JSON object"}), 400
        with _lock:
            ctx = _build_context()
            cfg = ctx["cfg"]
            updated = []
            # merge ONLY non-empty values; opt_secret / roblox_cloud_api_key are
            # manual-forever and are never read or written here.
            mapping = {
                "roblox_cookie": ("credentials", "roblox_cookie"),
                "roli_data": ("rolimons", "roli_data"),
                "roli_verification": ("rolimons", "roli_verification"),
            }
            for field, (section, key) in mapping.items():
                value = body.get(field)
                if isinstance(value, str) and value.strip():
                    if cfg[section].get(key) != value:
                        cfg[section][key] = value
                        updated.append(key)
            user_id = body.get("user_id")
            if user_id not in (None, ""):
                try:
                    user_id = int(user_id)
                except (TypeError, ValueError):
                    return jsonify({"error": "user_id must be an integer"}), 400
                if cfg.get("app", {}).get("user_id") != user_id:
                    cfg.setdefault("app", {})["user_id"] = user_id
                    updated.append("user_id")
            if updated:
                core_config.save_config(cfg)
        return jsonify({"ok": True, "updated": updated})

    return app


if __name__ == "__main__":
    create_app().run(port=5000, debug=False, use_reloader=False)
