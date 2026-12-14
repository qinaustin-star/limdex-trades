"""Automatic recipient lookup, validation, presentation and run-scoped filtering."""
from copy import deepcopy
import os
import threading
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect

from core import config, recipient_metrics as metrics
from executor.trade_bot import TradeBotService
from tests.offline_badge_ui import app as fixture_app
from tests.test_trade_bot import FakeClient, _StableTmpTestCase, _seed_group
from webui import server


def owner(uid, days=5, last=1):
    return dict(user_id=uid, uaid=str(uid), username="example", last_online_days=last, days_owned=days)


def group(name, **items):
    return {"type": name, "required_items": items}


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

    def save(self, **changes):
        return self.client.post("/api/config", json={"filters": changes})

    def test_default_and_old_settings_skip_cache_and_lookups(self):
        with mock.patch.object(metrics, "RecipientProfiles", side_effect=AssertionError("unexpected lookup")):
            for settings in ({}, self.filters, {"include_unknown_recipients": True}):
                self.service.cfg["filters"] = settings
                self.assertTrue(self.service._load_recipient_exclusions())
                self.assertFalse(self.service._recipient_excluded(222))
                with mock.patch.object(self.service, "_get_raw_item_owners", return_value=[owner(222)]):
                    result = self.service.find_candidates([group("test", a=1)])
                    self.assertIn(222, result["test"]["candidates"])
        self.assertEqual(self.client.post("/api/recipient-metrics", data=b"old").status_code, 404)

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

    def test_sender_settings_in_chromium(self):
        fixture = fixture_app.test_client()
        errors = []

        def route(r):
            url = urlsplit(r.request.url)
            if url.hostname != "recipients.test":
                errors.append("external request")
                r.abort()
                return
            client = self.client if url.path == "/api/config" else fixture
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
            expect(panel.locator('input[type="file"]')).to_have_count(0)
            expect(panel).not_to_contain_text("CSV")
            help_button = panel.get_by_role("button", name="Recipient filter help")
            guide = panel.locator("#metricGuide")
            expect(guide).to_be_hidden()
            help_button.click()
            expect(help_button).to_have_attribute("aria-expanded", "true")
            expect(guide).to_be_visible()
            expect(guide).to_contain_text("automatically")
            help_button.press("Enter")
            expect(guide).to_be_hidden()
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
            browser.close()
        self.assertEqual(errors, [])

    def test_active_run_rejects_changed_limits(self):
        self.service._status.update(running=True, awaiting_review=True)
        self.assertEqual(self.save(min_trade_ads=0).status_code, 409)
        self.assertEqual(self.save(include_unknown_recipients=True).status_code, 409)

    def test_first_100_eligible_after_cheap_filters_and_duplicates(self):
        self.filters.update(min_inventory_value=45000, max_inventory_value=70000,
                            min_trade_ads=11, max_trade_ads=12, exclude_top_value_count=100)
        ranking = {"ranked_user_ids": tuple(map(str, range(1, 101))),
                   "from_cache": True, "persisted": True}
        with mock.patch("core.top_value_exclusions.TopValueExclusions.load", return_value=ranking):
            self.assertTrue(self.service._load_recipient_exclusions())
        owners = [owner(1), owner(2), owner(2000, last=300), owner(2001, days=0),
                  owner(101), owner(101)] + [owner(n) for n in range(102, 600)]
        def fake(uid):
            return (45000, 11) if int(uid) % 2 else (69999, 13)
        with mock.patch.object(self.service, "_get_raw_item_owners", return_value=owners), \
                mock.patch.object(metrics.RecipientProfiles, "_fetch", side_effect=fake) as fetch:
            result = self.service.find_candidates([group("match", a=1), group("again", a=1)])
        for name in ("match", "again"):
            self.assertEqual(set(result[name]["candidates"]), set(range(101, 300, 2)))
        self.assertCountEqual([call.args[0] for call in fetch.call_args_list], map(str, range(101, 300)))
        self.assertFalse(self.service._recipient_excluded(101))
        self.assertTrue(self.service._recipient_excluded(102))
        # Unseen IDs and filtered owners cannot initiate later inventory or profile calls.
        with mock.patch.object(self.service, "_target_inventory", side_effect=AssertionError("fetched")):
            for user in (1, 102, 302, 2000):
                self.assertFalse(self.service.send_trade(user, "fixture", [], "match", []))
        self.assertEqual(self.service.client.sent, [])

    def test_intersection_and_quantities_precede_profile_fetch(self):
        self.filters.update(max_trade_ads=0)
        self.assertTrue(self.service._load_recipient_exclusions())
        unnamed = dict(owner(6), username="")
        by_id = {"a": [owner(1), owner(2), owner(3), owner(3), owner(4), owner(4), unnamed, unnamed],
                 "b": [owner(2), owner(3), owner(4), owner(5), owner(6)],
                 "c": [owner(4), owner(9)]}
        with mock.patch.object(self.service, "_get_raw_item_owners", side_effect=by_id.get), \
                mock.patch.object(metrics.RecipientProfiles, "_fetch", return_value=(None, 0)) as fetch:
            result = self.service.find_candidates([group("all", a=2, b=1), group("another", b=1, c=1)])
        self.assertEqual(set(result["all"]["candidates"]), {3, 4})
        self.assertEqual(set(result["another"]["candidates"]), {4})
        self.assertCountEqual([c.args[0] for c in fetch.call_args_list], ["3", "4"])

    def test_lookups_overlap_next_owner_page(self):
        self.filters.update(min_trade_ads=1)
        self.assertTrue(self.service._load_recipient_exclusions())
        started, other = threading.Event(), threading.Event()
        def fetch(uid):
            started.set()
            self.assertTrue(other.wait(2))
            return (100, 1)
        def owners(asset):
            if asset == "b":
                self.assertTrue(started.wait(2))
                other.set()
            return [owner(123)]
        with mock.patch.object(self.service, "_get_raw_item_owners", side_effect=owners), \
                mock.patch.object(metrics.RecipientProfiles, "_fetch", side_effect=fetch) as request:
            result = self.service.find_candidates([group("first", a=1), group("second", b=1)])
        self.assertEqual(list(result), ["first", "second"])
        self.assertEqual(request.call_count, 1)

    def test_invalid_filters_and_fetch_failures_block_even_with_unknown_allowed(self):
        self.filters["min_trade_ads"] = True
        self.assertFalse(self.service._load_recipient_exclusions())
        self.filters.update(min_trade_ads=5, include_unknown_recipients=True)
        _seed_group()
        self.service._review_required = True
        with mock.patch.object(self.service, "_get_raw_item_owners", return_value=[owner(102)]), \
                mock.patch.object(metrics.RecipientProfiles, "_fetch", side_effect=metrics.MetricsError("Unavailable")), \
                mock.patch.object(self.service, "live_webhook") as hook, \
                mock.patch.object(self.service, "_await_prepared_review") as review:
            self.service.run()
        hook.assert_not_called()
        review.assert_not_called()
        self.assertEqual(self.service.status()["last_error"], "Unavailable")
        self.assertTrue(self.service._recipient_excluded(102))
        self.assertFalse(self.service.client.sent)

    def test_stop_during_profile_checks_never_enters_review(self):
        self.filters["min_trade_ads"] = 1
        _seed_group()
        self.service._review_required = True
        def stop(uid):
            self.service.stop()
            return 10000, 1
        with mock.patch.object(self.service, "_get_raw_item_owners", return_value=[owner(n) for n in range(1, 101)]), \
                mock.patch.object(metrics.RecipientProfiles, "_fetch", side_effect=stop) as fetch, \
                mock.patch.object(self.service, "_await_prepared_review") as review:
            self.service.run()
        self.assertLessEqual(fetch.call_count, metrics.WORKERS)
        review.assert_not_called()
        self.assertFalse(self.service.client.sent)
        self.assertEqual(self.service.status()["summary"], "Stopped")

    def test_simultaneous_groups_share_in_flight_requests(self):
        self.filters["min_trade_ads"] = 1
        self.assertTrue(self.service._load_recipient_exclusions())
        barrier = threading.Barrier(2)
        def fetch(uid):
            if uid in {"1", "3"}:
                barrier.wait(timeout=2)
            return 10000, 1
        rows = {"a":[owner(1), owner(2)], "b":[owner(2), owner(3)]}
        with mock.patch.object(self.service, "_get_raw_item_owners", side_effect=rows.get), \
                mock.patch.object(metrics.RecipientProfiles, "_fetch", side_effect=fetch) as request:
            groups = self.service.find_candidates([group("first", a=1), group("next", b=1)])
        self.assertCountEqual([call.args[0] for call in request.call_args_list], ["1", "2", "3"])
        self.assertEqual(set(groups["first"]["candidates"]), {1, 2})
        self.assertEqual(set(groups["next"]["candidates"]), {2, 3})

    def test_prepared_run_freezes_decisions_through_review(self):
        _seed_group()
        self.filters.update(min_trade_ads=4, min_inventory_value=500)
        with mock.patch.object(self.service, "_get_raw_item_owners", return_value=[owner(9), owner(10)]), \
                mock.patch.object(self.service, "live_webhook"), \
                mock.patch.object(self.service, "_avatar_prefetch"), \
                mock.patch.object(metrics.RecipientProfiles, "_fetch",
                                  side_effect=lambda uid:(500, 4 if uid=="10" else 3)) as fetch:
            def review(count):
                self.assertEqual(count, 1)
                self.assertEqual([row["user_id"] for row in self.service.last_user_priority], [10])
                self.assertFalse(self.service.client.sent)
                self.filters["min_trade_ads"] = 100
                self.assertFalse(self.service._recipient_excluded(10))
                self.assertTrue(self.service._recipient_excluded(9))
                self.assertTrue(self.service._recipient_excluded(11))
                return False
            self.service._review_required = True
            with mock.patch.object(self.service, "_await_prepared_review", side_effect=review) as review_step:
                self.service.run()
            review_step.assert_called_once()
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(self.service.client.sent, [])
