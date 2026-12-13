"""Real-page offline checks. No app server, config files, or external traffic."""
import importlib.util
import json
import mimetypes
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
import unittest
from urllib.parse import urlsplit

from flask import Flask, render_template
from core.config import _DEFAULTS

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Optional Playwright not installed")
class UsdLockupBrowserTest(unittest.TestCase):
    def test_pending_combo_and_upgrade_allow_switching_and_editing_before_completion(self):
        from playwright.sync_api import sync_playwright

        # Standalone template renderer: deliberately never import webui.server.
        app = Flask("offline_usd_fixture", template_folder=str(ROOT / "webui/templates"),
                    static_folder=str(ROOT / "webui/static"), static_url_path="/static")
        cfg = deepcopy(_DEFAULTS)
        cfg["app"].update(user_id="7", theme="dark")
        cfg["finders"]["upgrade"].update(robux=0, robux_group_amount=100)
        cfg["pricing"]["robux_conversion"].update(enabled=True, usd_per_1000="3")
        with app.test_request_context():
            html = render_template("index.html", theme="dark", startup_config=cfg)
        instance = {"asset_id": 101, "idx": 0, "name": "Fixture Hat", "ccid": "fixture-copy",
                    "rap": 90, "value": 100, "serial_number": 1, "is_on_hold": False,
                    "upgrade_excluded": False, "hard_excluded": False, "value_typed": "",
                    "image_url": "/static/item-badges/rare.png"}
        requested = []
        external = []

        def fixture(route):
            url = urlsplit(route.request.url)
            if url.hostname != "offline.test":
                external.append(url.hostname)
                return route.abort()
            path = url.path
            requested.append(path)
            if path == "/":
                return route.fulfill(body=html, content_type="text/html")
            if path.startswith("/static/"):
                file = (ROOT / "webui/static" / path.removeprefix("/static/")).resolve()
                if file.is_relative_to((ROOT / "webui/static").resolve()) and file.is_file():
                    return route.fulfill(body=file.read_bytes(), content_type=mimetypes.guess_type(file)[0] or "application/octet-stream")
                return route.fulfill(status=404)
            data = {
                "/api/config": cfg if route.request.method == "GET" else {"ok": True},
                "/api/gate": {"instances": [instance]},
                "/api/workspace": {"workspace": None, "summary": {"has_work": False},
                                   "queue": {"queue": [], "contributions": [], "revision": 0}, "active": False},
                "/api/queue": {"queue": [], "contributions": [], "revision": 0},
                "/api/catalog/lookup": {"rows": []},
                "/api/pricing/catalog": {
                    "items": {"101": {"value": "80", "usd": "12.50", "usd_available": True}},
                    "item_badges": {}, "routility_available": True, "stale": False, "fetched_at": 100},
            }.get(path)
            if data is None:
                return route.fulfill(status=404, json={"error": "unimplemented offline fixture route"})
            return route.fulfill(body=json.dumps(data), content_type="application/json")

        # ExitStack closes Chromium before the Playwright context stops, even
        # when a UI assertion fails; unittest cleanup would run too late.
        with sync_playwright() as p, ExitStack() as cleanup:
            try:
                browser = p.chromium.launch(headless=True)
            except Exception as exc:
                raise unittest.SkipTest(f"Optional Chromium unavailable: {exc}")
            cleanup.callback(browser.close)
            page = browser.new_page(reduced_motion="reduce")
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route("**/*", fixture)
            page.goto("http://offline.test/")
            page.wait_for_function("state.userId==='7' && state.inv.length===1")
            page.locator("#downCards .card").click()
            page.locator("#comboBasis").click()
            page.locator("#comboBasis").click()
            page.locator("#t2").fill("12.50")
            page.evaluate("""() => {
                const realFetch=window.fetch;
                window.generationBodies=[];
                window.fetch=(url,options)=>{
                  if(!String(url).includes('/generate'))return realFetch(url,options);
                  const body=JSON.parse(options.body);window.generationBodies.push(body);
                  return new Promise(resolve=>{window.finishGeneration=()=>resolve({ok:true,json:async()=>({results:[],generation:{basis:body.basis}})});});
                };
            }""")
            page.locator("#comboGenBtn").click()
            page.wait_for_function("genBusy && typeof window.finishGeneration==='function'")
            self.assertTrue(page.locator("#comboBasis").is_enabled())
            self.assertTrue(page.locator("#upgradeBasis").is_enabled())
            self.assertFalse(page.locator("#comboGenBtn").is_enabled())
            for _ in range(3):
                page.locator("#comboBasis").click()
            self.assertEqual(page.locator("#t2").input_value(), "12.50")
            page.locator("#t2").fill("13.25")
            self.assertTrue(page.evaluate("genBusy"))
            page.evaluate("window.finishGeneration();window.finishGeneration=null")
            page.wait_for_function("!genBusy")
            self.assertEqual(page.locator("#t2").input_value(), "13.25")
            page.evaluate("closeTargets(); show(2)")
            page.locator("#upgradeBasis").click()
            page.locator("#upgradeBasis").click()
            page.locator("#invBody input.val").fill("1.25")
            page.locator("#upgradeBtn").click()
            page.wait_for_function("genBusy && typeof window.finishGeneration==='function'")
            self.assertTrue(page.locator("#upgradeBasis").is_enabled())
            page.locator("#upgradeBasis").click()
            page.locator("#invBody input.val").fill("100")
            page.locator("#upgradeBasis").click()
            page.locator("#invBody input.val").fill("80")
            page.locator("#upgradeBasis").click()
            self.assertEqual(page.locator("#invBody input.val").input_value(), "1.25")
            page.locator("#invBody input.val").fill("1.30")
            self.assertTrue(page.evaluate("genBusy"))
            self.assertEqual(page.evaluate("window.generationBodies[1].value_overrides['101']"), "1.25")
            page.evaluate("window.finishGeneration();window.finishGeneration=null")
            page.wait_for_function("!genBusy")
            self.assertEqual(page.locator("#invBody input.val").input_value(), "1.30")
            self.assertEqual(errors, [])
            self.assertEqual(external, [])
            self.assertFalse(any(path.startswith("/api/send") for path in requested))
