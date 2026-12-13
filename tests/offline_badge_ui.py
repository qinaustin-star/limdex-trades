"""Disposable localhost-only fixture for item badge screenshots."""
from flask import Flask, jsonify, render_template
from copy import deepcopy
from core.config import _DEFAULTS


ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
app = Flask(__name__, template_folder=str(ROOT / "webui" / "templates"),
            static_folder=str(ROOT / "webui" / "static"))
FULL = ["projected", "hyped", "hoarded", "ultra-rare"]
ITEMS = {
    "101": {"name": "A deliberately long fixture item name that should wrap safely",
            "projected": True, "hyped": True, "hoarded": True, "ultra": True},
    "202": {"name": "Rare only", "rare": True},
    "303": {"name": "Fixture bundle", "rare": True},
    "404": {"name": "No flags", "priceBasis": "usd", "usd": 1.25},
}


def _rows():
    return [{"asset_id": asset, "name": meta["name"], "acronym": "FX",
             "rap": 1000, "value": 1200, "ccid": f"fixture-{asset}-{n}",
             "serial_number": n, "is_on_hold": asset == "101" and n == 2,
             "image_url": "/static/item-badges/rare.png", "badges": FULL if asset == "101" else
             (["rare"] if asset in ("202", "303") else [])}
            for asset, meta in ITEMS.items() for n in range(1, 3 if asset == "101" else 2)]


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/config")
def config():
    cfg=deepcopy(_DEFAULTS)
    cfg["app"].update(user_id="77",theme="dark")
    cfg["pricing"]["robux_conversion"]["enabled"]=False
    return jsonify(cfg)


@app.post("/api/config")
def config_update():
    return jsonify({"ok": True})


@app.get("/api/gate")
def gate():
    return jsonify({"instances": _rows()})


@app.get("/api/pricing/catalog")
def pricing_catalog():
    return jsonify({"items": {
        "101":{"value":"800","usd":"1.25","usd_eligible":True},
        "202":{"priceBasis":"rap","value":"500","usd":"2.25","usd_available":True,"usd_eligible":False},
        "303":{"priceBasis":"rap","value":None,"usd":"0.50","usd_available":True,"usd_eligible":False},
        "404":{"priceBasis":"unknown","value":"100","usd":"1.25","usd_available":True,"usd_eligible":False}},
        "stale":False,"fetched_at":100,"item_badges": {
        "101": FULL, "202": ["rare"], "303": ["rare"], "404": []},
        "routility_at": 100, "routility_available": True})


@app.get("/api/catalog/search")
def catalog_search():
    return jsonify({"item_badges": {"101": FULL, "202": ["rare"], "303": ["rare"],
                                     "404": []},
                    "rows": [{"id": "101", "name": ITEMS["101"]["name"],
                              "value": 1200, "rap": 1000,
                              "image_url": "/static/item-badges/rare.png", "badges": FULL},
                             {"id": "202", "name": "Rare only", "value": 500,
                              "rap": 400, "image_url": "/static/item-badges/rare.png",
                              "badges": ["rare"]}]})


@app.post("/api/catalog/lookup")
def catalog_lookup():
    return jsonify({"rows": []})


@app.get("/api/users/preview")
def users_preview():
    return jsonify({"item_badges": {"101": FULL, "202": ["rare"], "303": ["rare"],
                                     "404": []},
                    "preview": [{"user_id": 8, "username": "Fixture", "rank": 1,
                                  "oldest_days": 4, "trades": [{"type": "Fixture",
                                  "offer": [{"id": "101", "name": ITEMS["101"]["name"],
                                             "qty": 1, "value": 1200, "image": "",
                                             "badges": FULL}],
                                  "required": [{"id": "202", "name": "Rare only", "qty": 1,
                                                "value": 500, "image": "", "badges": ["rare"]}],
                                  "offering_robux": 100, "required_robux": 0}]}]})


@app.get("/api/queue")
def queue():
    return jsonify({"queue": []})


@app.get("/api/send/status")
@app.get("/api/send/jobs")
@app.get("/api/send/log")
def send_readonly():
    return jsonify({"phase": "idle", "cells": [], "entries": [], "preview": []})


@app.post("/api/send/start")
def reject_send():
    return jsonify({"error": "offline fixture never sends trades"}), 403


@app.route("/api/<path:_path>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def reject_unimplemented(_path):
    return jsonify({"error": "offline fixture route not implemented"}), 403


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=58321, threaded=True, use_reloader=False)
