"""Offline CSV import, validation, presentation and run-scoped filtering."""
from copy import deepcopy
import os
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect

from core import config, recipient_metrics as metrics
from executor.trade_bot import TradeBotService
from tests.offline_badge_ui import app as fixture_app
from tests.test_trade_bot import FakeClient, _StableTmpTestCase
from webui import server


HEADER = b"user_id,inventory_value,trade_ads\n"
SAMPLE = HEADER + b"101,45000,12\n102,72000,\n103,,0\n104,70000,11\n105,44000,10\n"
API = "/api/recipient-metrics"


class RecipientMetricsTests(_StableTmpTestCase):
    def setUp(self):
        super().setUp()
        self.cfg = deepcopy(config._DEFAULTS)
        self.cfg["app"]["user_id"] = 77
        self.filters = self.cfg["filters"]
        self.service = TradeBotService(FakeClient(), self.cfg, log_fn=lambda msg: None)
        self.ctx = {"cfg": self.cfg, "bot": self.service, "client": self.service.client, "log": []}
        self.path = Path(self._tmp) / "config.json"
        self.enterContext(mock.patch.object(config, "config_path", return_value=str(self.path)))
        self.enterContext(mock.patch.object(server, "_build_context", return_value=self.ctx))
        self.client = server.create_app().test_client()

    def post(self, data=SAMPLE):
        return self.client.post(API, data=data, content_type="text/csv")

    def save(self, **changes):
        return self.client.post("/api/config", json={"filters": changes})

    def test_default_and_old_settings_do_not_read_metrics(self):
        with mock.patch.object(metrics, "read", side_effect=AssertionError("unexpected read")):
            for filters in ({}, self.filters, {"include_unknown_recipients": True}):
                self.assertIsNone(metrics.load_exclusion_test(filters))
            self.assertTrue(self.service._load_recipient_exclusions())
            self.assertFalse(self.service._recipient_excluded(222))

    def test_csv_validation_preserves_previous_file_and_never_echoes_rows(self):
        expected = {"count": 5, "inventory_value": 4, "trade_ads": 4}
        self.assertEqual(self.post(b"\xef\xbb\xbf" + SAMPLE).json, expected)
        original = metrics.path().read_bytes()
        self.assertEqual(self.client.get(API).json, expected)
        for data in (b"", HEADER, b"other_header\n", HEADER+b"\xff", HEADER+b"101,,",
                     HEADER+b"1,2,3,4", HEADER+b"1,2", HEADER+b"1,2,=FORMULA",
                     HEADER+b"0,2,3", HEADER+b"01,2,3", HEADER+b"101,2.0,3",
                     HEADER+b"101,-1,", HEADER+b"101,,9007199254740992",
                     SAMPLE+b"101,12,5", HEADER+b'101,1,"2',
                     SAMPLE+b"x"*metrics.MAX_BYTES):
            response = self.post(data)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("FORMULA", response.text)
            self.assertEqual(metrics.path().read_bytes(), original)
        with mock.patch.object(metrics, "MAX_ROWS", 2):
            self.assertEqual(self.post().status_code, 400)
        with mock.patch("os.replace", side_effect=OSError("private resource")):
            response = self.post(HEADER+b"1,2,3")
            self.assertEqual(response.status_code, 500)
            self.assertNotIn("private resource", response.text)
        self.assertEqual(metrics.path().read_bytes(), original)
        self.assertFalse(list(self.path.parent.glob("*.tmp")))
        self.assertEqual(self.client.post(API, json={}).status_code, 415)
        self.assertEqual(self.client.delete(API, headers={"Origin":"https://other.test"}).status_code, 403)
        self.assertEqual(self.client.delete(API).json["count"], 0)
        self.assertFalse(metrics.path().exists())
        self.assertEqual(self.client.get(API).json["count"], 0)

    def test_settings_merge_validates_bounds_and_can_clear(self):
        self.assertEqual(self.save(min_trade_ads=5, max_inventory_value=0).status_code, 200)
        old = self.path.read_bytes()
        for changes in ({"max_trade_ads": 4}, {"min_inventory_value": 1},
                        {"min_trade_ads": 7, "max_trade_ads": 6},
                        {"include_unknown_recipients": 1},
                        *({"min_trade_ads": bad} for bad in (True, False, -1, 1.2, "0", [], {}, 2**53))):
            self.assertEqual(self.save(**changes).status_code, 400)
            self.assertEqual(self.path.read_bytes(), old)
        self.assertEqual(self.save(min_trade_ads=None).status_code, 200)
        saved = config._upgrade_loaded(config._read_json(str(self.path)))["filters"]
        self.assertIsNone(saved["min_trade_ads"])
        self.assertEqual(saved["max_inventory_value"], 0)

    def test_active_run_rejects_limits_import_and_clear(self):
        self.post()
        self.service._status.update(running=True, awaiting_review=True)
        self.assertEqual(self.save(min_trade_ads=0).status_code, 409)
        self.assertEqual(self.save(include_unknown_recipients=True).status_code, 409)
        self.assertEqual(self.post(HEADER + b"1,2,3").status_code, 409)
        self.assertEqual(self.client.delete(API).status_code, 409)
        self.assertEqual(metrics.path().read_bytes(), SAMPLE)

    def test_unknown_policy_partial_rows_and_zero(self):
        self.post()
        self.filters.update(min_inventory_value=45000, max_inventory_value=72000,
                            min_trade_ads=0, max_trade_ads=11)
        for keep, allowed in ((False, [104]), (True, [102, 103, 104, 106])):
            self.filters["include_unknown_recipients"] = keep
            excluded = metrics.load_exclusion_test(self.filters)
            self.assertEqual([uid for uid in range(101, 107) if not excluded(uid)], allowed)
        excluded = metrics.load_exclusion_test({"max_trade_ads": 0})
        self.assertFalse(excluded("103"))
        self.assertTrue(excluded(102))

    def test_missing_file_malformed_limits_and_absent_column_block_run(self):
        self.filters.update(min_trade_ads=0, include_unknown_recipients=True)
        for bad in (None, b"corrupt", HEADER+b"1,500,"):
            if bad:
                metrics.path().write_bytes(bad)
            self.assertFalse(self.service._load_recipient_exclusions())
            self.assertTrue(self.service._recipient_excluded("101"))
            self.assertIsNotNone(self.service.status()["last_error"])
        self.post()
        self.filters["min_trade_ads"] = True
        self.assertFalse(self.service._load_recipient_exclusions())
        self.assertTrue(self.service._recipient_excluded("101"))

    def test_frozen_run_before_owner_cap_composes_with_ranking_and_guards_direct_send(self):
        self.post()
        self.filters.update(min_inventory_value=45000, max_inventory_value=70000,
                            min_trade_ads=11, max_trade_ads=12, exclude_top_value_count=100)
        ranking = {"ranked_user_ids": tuple(map(str, range(2, 102))),
                   "from_cache": True, "persisted": True}
        with mock.patch("core.top_value_exclusions.TopValueExclusions.load", return_value=ranking):
            self.assertTrue(self.service._load_recipient_exclusions())
        metrics.path().write_bytes(HEADER+b"102,50000,11")
        owners = [{"user_id": n, "uaid": str(n), "last_online_days": 1, "days_owned": 5}
                  for n in range(101, 107)]
        with mock.patch.object(self.service, "_get_raw_item_owners", return_value=owners):
            self.assertEqual(self.service.get_item_owners(1, max_users=1), [owners[3]])
        with mock.patch.object(self.service, "_target_inventory", side_effect=AssertionError("fetched")):
            self.assertFalse(self.service.send_trade(102, "fixture", [], "T", [{"type":"T"}]))
        self.assertEqual(self.service.client.sent, [])
        self.filters["exclude_top_value_count"] = 0
        self.assertTrue(self.service._load_recipient_exclusions())
        self.assertFalse(self.service._recipient_excluded(102))
        self.assertTrue(self.service._recipient_excluded(104))

    def test_sender_settings_in_chromium(self):
        fixture = fixture_app.test_client()
        errors = []

        def route(r):
            url = urlsplit(r.request.url)
            if url.hostname != "recipients.test":
                errors.append("external request")
                r.abort()
                return
            client = self.client if url.path in ("/api/config", API) else fixture
            response = client.open(url.path + ("?" + url.query if url.query else ""),
                                   method=r.request.method, data=r.request.post_data_buffer,
                                   content_type=r.request.headers.get("content-type"))
            r.fulfill(status=response.status_code, body=response.data, content_type=response.content_type)
            response.close()

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 1250, "height": 960}, reduced_motion="reduce")
            page.set_default_timeout(4000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", route)
            page.goto("http://recipients.test/")
            page.evaluate("openSettings()")
            page.locator("#settingsBody summary", has_text="Sender").click()
            panel = page.locator(".recipient-metrics")
            status = panel.locator(".metric-status")
            expect(status).to_contain_text("No CSV")
            help_button = panel.get_by_role("button", name="Recipient filter help")
            guide = panel.locator("#metricGuide")
            expect(guide).to_be_hidden()
            help_button.click()
            expect(help_button).to_have_attribute("aria-expanded", "true")
            expect(guide).to_be_visible()
            expect(guide).to_contain_text("user_id,inventory_value,trade_ads")
            help_button.press("Enter")
            expect(guide).to_be_hidden()
            panel.locator('input[type="file"]').set_input_files(
                {"name":"example.csv", "mimeType":"text/csv", "buffer":SAMPLE})
            expect(status).to_have_text("5 users / 4 values / 4 ad counts")
            minimum = panel.get_by_label("Min inventory value")
            maximum = panel.get_by_label("Max inventory value")
            save = page.get_by_role("button", name="Save changes")
            minimum.fill("-5")
            save.click()
            expect(page.locator("#settingsStatus")).to_contain_text("non-negative")
            minimum.fill("45000")
            maximum.fill("0")
            save.click()
            expect(page.locator("#settingsStatus")).to_contain_text("cannot exceed")
            maximum.fill("70000")
            panel.get_by_label("Min trade ads").fill("0")
            panel.get_by_label("Max trade ads").fill("12")
            save.click()
            expect(page.locator("#settingsStatus")).to_have_text("Saved.")
            page.evaluate("async()=>{closeSettings();show(4);await syncQuickSettings()}")
            page.locator("#sendOptions summary").click()
            page.get_by_role("button", name="Recipient filters (limits on)").click()
            expect(minimum).to_be_focused()
            expect(minimum).to_have_value("45000")
            expect(panel.get_by_label("Min trade ads")).to_have_value("0")
            expect(status).to_contain_text("5 users")
            if os.getenv("RECIPIENT_METRICS_SCREENSHOT"):
                panel.screenshot(path=os.environ["RECIPIENT_METRICS_SCREENSHOT"])
            page.set_viewport_size({"width": 375, "height": 920})
            self.assertTrue(panel.evaluate("p=>p.scrollWidth<=p.clientWidth+1"))
            help_button.click()
            self.assertTrue(panel.evaluate("p=>p.scrollWidth<=p.clientWidth+1"))
            help_button.click()
            minimum.fill("")
            save.click()
            expect(page.locator("#settingsStatus")).to_have_text("Saved.")
            self.assertIsNone(self.cfg["filters"]["min_inventory_value"])
            panel.get_by_role("button", name="Clear data").click()
            page.get_by_role("button", name="Clear data").last.click()
            expect(status).to_contain_text("No CSV")
            self.assertFalse(metrics.path().exists())
            browser.close()
        self.assertEqual(errors, [])
