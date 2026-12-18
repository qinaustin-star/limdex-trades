"""Exercise the bundled Discord Settings controls against synthetic replies only."""
import unittest
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from tests.offline_badge_ui import app


class DiscordSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = sync_playwright().start()
        cls.browser = cls.engine.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.engine.stop()

    def setUp(self):
        self.client = app.test_client()
        self.page = self.browser.new_page(viewport={"width": 410, "height": 645}, reduced_motion="reduce")
        self.page.set_default_timeout(4000)
        self.errors = []
        self.posts = []
        self.offline = False
        self.deny_route = False
        self.state = dict(available=True, configured=False, connected=False, pending=False,
                          destinations=[], default="", routes={}, message="")
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.route("**/*", self.serve)
        self.page.goto("http://notifications.test/")
        self.page.wait_for_function("typeof openSettings === 'function'")
        self.group = self.page.locator(".discord-settings")
        self.panel = self.group.locator(".discord-connect")
        self.picker = self.panel.get_by_role("combobox", name="Trades alert channel")
        self.open()

    def open(self):
        self.page.evaluate("openSettings()")
        self.group.locator("summary").first.click()

    def reopen(self):
        self.page.evaluate("closeSettings()")
        self.open()

    def tearDown(self):
        self.page.close()
        self.assertEqual(self.errors, [])

    def serve(self, route):
        req = route.request
        url = urlsplit(req.url)
        if url.hostname != "notifications.test":
            self.errors.append("Unexpected outbound request")
            return route.abort()
        if url.path.startswith("/api/discord/connect/"):
            action = url.path.split("/")[-1]
            if action == "status":
                if self.offline:
                    return route.abort()
                return route.fulfill(json=self.state)
            data = req.post_data_json
            self.posts.append((req.method, action, data))
            if action in ("start", "cancel"):
                self.state.update(pending=action == "start")
            if action == "test":
                return route.fulfill(status=403, json={"ok": False, "message": "No access."})
            if action == "route":
                if self.deny_route:
                    return route.fulfill(status=403, json={"ok": False, "message": "No access."})
                self.assertEqual(data["feature"], "trades")
                if data["id"]:
                    self.state["routes"][data["feature"]] = data["id"]
                else:
                    self.state["routes"].pop(data["feature"], None)
            if action == "label":
                channel = next(item for item in self.state["destinations"] if item["id"] == data["id"])
                channel["label"] = data["label"]
            if action == "disconnect":
                self.state.update(connected=False, destinations=[], default="", routes={})
            return route.fulfill(json={"ok": True, "message": "Saved."})
        response = self.client.open(url.path + ("?" + url.query if url.query else ""),
                                    method=req.method, data=req.post_data_buffer,
                                    content_type=req.headers.get("content-type"))
        route.fulfill(status=response.status_code, body=response.data, content_type=response.content_type)
        response.close()

    def press(self, text):
        self.panel.get_by_role("button", name=text, exact=True).first.click()

    def connect(self):
        self.state.update(configured=True, connected=True, pending=False, default="101",
                          destinations=[{"id": "101", "label": "#alerts"}])

    def test_connection_cancel_poll_reopen_and_confirmed_local_removal(self):
        self.press("Connect Discord")
        expect(self.panel).to_contain_text("Finish connecting")
        self.press("Cancel")
        self.press("Connect Discord")
        expect(self.panel).to_contain_text("Finish connecting")
        self.connect()
        expect(self.picker.locator("option:checked")).to_have_text("★ #alerts · Default")
        expect(self.picker.locator("option")).to_have_count(2)
        expect(self.panel.locator(".discord-routes")).to_have_count(0)
        self.assertEqual(self.posts, [("POST", name, {}) for name in ("start", "cancel", "start")])
        self.press("Send test alert")
        expect(self.panel).to_contain_text("No access.")
        self.assertEqual(self.posts[-1], ("POST", "test", {"id": "101"}))
        self.press("Manage")
        label = self.panel.get_by_label("Local channel label")
        label.fill("#alerts <b>private</b>")
        self.press("Save label")
        expect(self.panel).to_contain_text("#alerts <b>private</b>")
        expect(self.panel.locator("b")).to_have_count(0)
        self.reopen()
        expect(self.panel).to_contain_text("#alerts <b>private</b>")
        self.press("Manage")
        self.press("Disconnect")
        self.press("Cancel")
        self.assertEqual(self.posts[-1][1], "label")
        self.press("Manage")
        self.press("Disconnect")
        self.press("Disconnect")
        expect(self.panel).to_contain_text("Connect Discord")
        self.assertEqual(self.posts[-1], ("POST", "disconnect", {"id": "101"}))

    def test_one_picker_switches_only_trades_and_tests_the_active_channel(self):
        self.connect()
        self.state["destinations"].append({"id": "202", "label": "#log"})
        self.state["routes"] = {"adurite": "202", "trade_alerts": ""}
        self.reopen()
        expect(self.picker.locator("option:checked")).to_have_text("★ #alerts · Default")
        expect(self.panel.locator("select")).to_have_count(1)
        expect(self.panel.locator(".discord-star,.discord-routes")).to_have_count(0)
        expect(self.panel.get_by_role("button")).to_have_text(["Send test alert", "Manage"])
        self.assertFalse(self.posts)
        self.picker.select_option("202")
        expect(self.picker).to_have_attribute("title", "#log")
        expect(self.picker).to_be_focused()
        self.press("Send test alert")
        expect(self.panel).to_contain_text("No access.")
        self.press("Manage")
        expect(self.panel.get_by_label("Local channel label")).to_have_value("#log")
        self.press("Cancel")
        self.picker.select_option(value="")
        expect(self.picker).to_have_attribute("title", "★ #alerts · Default")
        self.assertEqual(self.state["default"], "101")
        self.assertEqual(self.state["routes"], {"adurite": "202", "trade_alerts": ""})
        self.assertEqual(self.posts, [
            ("POST", "route", {"feature": "trades", "id": "202"}),
            ("POST", "test", {"id": "202"}),
            ("POST", "route", {"feature": "trades", "id": ""}),
        ])

    def test_connect_another_cancel_and_failed_selection_restore_the_current_channel(self):
        self.connect()
        self.state["destinations"].append({"id": "202", "label": "#log"})
        self.state["routes"] = {"trades": "202"}
        self.reopen()
        self.picker.select_option("connect")
        expect(self.panel).to_contain_text("Finish connecting")
        self.press("Cancel")
        expect(self.picker).to_have_value("202")
        self.deny_route = True
        self.picker.select_option(value="")
        expect(self.panel.locator(".discord-notice")).to_have_text("No access.")
        expect(self.picker).to_have_value("202")
        expect(self.picker).to_be_focused()
        self.assertEqual([action for _, action, _ in self.posts], ["start", "cancel", "route"])

    def test_existing_pin_is_distinct_from_default_even_with_duplicate_labels(self):
        self.connect()
        self.state["destinations"].append({"id": "202", "label": "#alerts"})
        self.state["routes"] = {"trades": "101"}
        self.page.set_viewport_size({"width": 320, "height": 555})
        self.reopen()
        expect(self.picker.locator("option:checked")).to_have_text("#alerts · 101")
        expect(self.picker.locator('option[value="202"]')).to_have_text("#alerts · 202")
        self.state.update(default="202")
        self.reopen()
        expect(self.picker.locator('option[value=""]')).to_have_text("★ #alerts · 202 · Default")
        expect(self.picker).to_have_value("101")
        self.assertFalse(self.posts)
        self.assertTrue(self.group.evaluate("el=>el.scrollWidth<=el.clientWidth+1"))

    def test_disconnected_trades_stays_off_until_a_channel_is_selected(self):
        self.connect()
        self.state["destinations"].append({"id": "202", "label": "Channel " + "8" * 20})
        self.state.update(routes={"trades": ""})
        self.page.set_viewport_size({"width": 320, "height": 555})
        self.reopen()
        expect(self.picker).to_have_value("off")
        expect(self.panel.get_by_role("button")).to_have_count(0)
        self.assertFalse(self.posts)
        self.picker.select_option("202")
        expect(self.panel.locator(".discord-notice")).to_have_text("Saved.")
        expect(self.picker).to_have_value("202")
        self.assertEqual(self.posts, [("POST", "route", {"feature": "trades", "id": "202"})])
        self.assertTrue(self.group.evaluate("el=>el.scrollWidth<=el.clientWidth+1"))

    def test_missing_default_does_not_choose_a_saved_channel(self):
        self.connect()
        self.state.update(default="", available=False)
        self.reopen()
        expect(self.picker).to_have_value("off")
        expect(self.picker.locator("option")).to_have_text(["Disconnected", "#alerts"])
        expect(self.panel.get_by_role("button")).to_have_count(0)
        self.assertFalse(self.posts)

    def test_shared_channels_hide_unused_legacy_setup_and_preserve_saved_fields(self):
        self.connect()
        self.reopen()
        expect(self.panel).to_contain_text("#alerts")
        legacy = self.group.locator(".discord-legacy")
        expect(legacy).to_be_hidden()
        legacy.locator("input[type=password]").evaluate("el=>el.value='fixture'")
        self.group.locator("summary").first.click()
        self.group.locator("summary").first.click()
        expect(legacy.locator("summary")).to_have_text("Saved bot settings (inactive)")
        expect(legacy.locator("input[type=password]")).to_have_value("fixture")
        self.assertFalse(self.posts)

    def test_build_without_oauth_retains_advanced_settings_and_retries(self):
        self.offline = True
        self.reopen()
        expect(self.panel).to_contain_text("Retry")
        self.offline = False
        self.state.update(available=False)
        self.press("Retry")
        expect(self.panel).to_contain_text("unavailable")
        self.group.locator(".discord-legacy summary").click()
        expect(self.group.locator(".discord-legacy input[type=password]")).to_be_visible()
        self.assertFalse(self.posts)
