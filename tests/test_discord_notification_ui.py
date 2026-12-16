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
        self.state = dict(available=True, configured=False, connected=False, pending=False,
                          destinations=[], default="", routes={}, message="")
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.route("**/*", self.serve)
        self.page.goto("http://notifications.test/")
        self.page.wait_for_function("typeof openSettings === 'function'")
        self.group = self.page.locator(".discord-settings")
        self.panel = self.group.locator(".discord-connect")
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
                self.state["routes"][data["feature"]] = data["id"]
            if action == "label":
                self.state["destinations"][0]["label"] = data["label"]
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
        expect(self.panel).to_contain_text("Default for Market and Trades")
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

    def test_disconnected_route_is_not_labeled_as_default(self):
        self.connect()
        self.state["destinations"].append({"id": "202", "label": "Channel " + "8" * 20})
        self.state.update(routes={"adurite": ""})
        self.page.set_viewport_size({"width": 320, "height": 555})
        self.reopen()
        select = self.panel.locator('select[data-feature="adurite"]')
        expect(select).to_have_value("off")
        select.select_option("202")
        expect(self.panel.locator(".discord-notice")).to_have_text("Saved.")
        expect(select).to_have_value("202")
        self.assertEqual(self.posts, [("POST", "route", {"feature": "adurite", "id": "202"})])
        self.assertTrue(self.group.evaluate("el=>el.scrollWidth<=el.clientWidth+1"))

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
