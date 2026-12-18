"""Click and keyboard coverage for the two independent drop check lists."""
from copy import deepcopy
import unittest

from playwright.sync_api import expect

from tests import test_compact_review as fixture


class DropPickerTests(unittest.TestCase):
    setUpClass = classmethod(fixture.CompactReviewTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.CompactReviewTests.tearDownClass.__func__)
    tearDown = fixture.CompactReviewTests.tearDown

    def setUp(self):
        fixture.CompactReviewTests.setUp(self)
        self.cfg = self.client.get("/api/config?full=1").get_json()
        self.cfg["drop_detection"]["drop_whitelist"] = [101]
        self.cfg["routility_drop_detection"]["drop_whitelist"] = [99]
        self.posts = []
        self.rows = [{"id": 101, "name": "Blue Crown"}, {"id": 158380697314856, "name": "Happy Face"},
                     {"id": 202, "name": "Long <name> " * 18}, {"id": "unsafe", "name": "Invalid"}]
        def save(route):
            if route.request.method == "GET":
                route.fulfill(json=self.cfg)
                return
            patch = route.request.post_data_json
            self.posts.append(deepcopy(patch))
            for key, changes in patch.items():
                self.cfg[key].update(changes)
            route.fulfill(json={"ok": True})
        p = self.page
        p.route("**/api/config?full=1", lambda r:r.fulfill(json=self.cfg))
        p.route("**/api/config", save)
        p.route("**/api/catalog/lookup?*", lambda r:r.fulfill(json={"rows": self.rows[:2]}))
        p.route("**/api/catalog/search?*", lambda r:r.fulfill(json={"rows": self.rows}))
        self.open()

    def open(self):
        self.page.evaluate("openSettings()")
        self.settings = self.page.locator("#settingsOverlay")
        self.first = self.settings.locator("details").filter(has_text="Rolimons Drop Detection")
        self.second = self.settings.locator("details").filter(has_text="RoUtility Drop Detection")
        self.first.locator("summary").click()

    def test_add_remove_save_and_reopen(self):
        expect(self.first.locator(".drop-chip")).to_have_text("Blue Crown")
        search = self.first.locator(".drop-picker input")
        search.fill("face")
        expect(self.first.locator(".drop-match")).to_have_count(2)
        search.press("ArrowDown")
        expect(self.first.locator(".drop-match").first).to_be_focused()
        self.page.keyboard.press("Enter")
        expect(self.first.locator(".drop-chip")).to_have_count(2)
        self.first.get_by_role("button", name="Remove Blue Crown").click()
        self.second.locator("summary").click()
        self.second.get_by_role("button",name="Remove ID 99").click()
        self.settings.get_by_role("button", name="Save changes").click()
        expect(self.page.locator("#settingsStatus")).to_have_text("Saved.")
        self.assertEqual(self.posts, [{"drop_detection": {"drop_whitelist": [158380697314856]},
                                       "routility_drop_detection": {"drop_whitelist": []}}])
        self.page.keyboard.press("Escape")
        self.open()
        expect(self.first.locator(".drop-chip")).to_have_text("Happy Face")
        expect(self.second.locator(".drop-chip")).to_have_count(0)

    def test_no_overflow_and_cancel(self):
        p = self.page
        p.set_viewport_size({"width": 375, "height": 700})
        search = self.first.locator(".drop-picker input")
        search.click()
        self.first.locator(".drop-match").last.click()
        expect(self.first.locator(".drop-chip")).to_have_count(2)
        self.assertTrue(self.first.evaluate("el=>el.scrollWidth <= el.clientWidth + 1"))
        self.assertEqual(p.locator(".drop-picker name").count(), 0)
        search.fill("abc")
        expect(self.first.locator(".drop-match")).to_have_count(1)
        p.keyboard.press("Escape")
        expect(self.first.locator(".drop-matches")).to_be_hidden()
        expect(self.settings).to_be_visible()
        p.keyboard.press("Escape")
        self.open()
        expect(self.first.locator(".drop-chip")).to_have_count(1)
        self.assertEqual(self.posts, [])

    def test_lookup_failure_retains_saved_id(self):
        p = self.page
        p.route("**/api/catalog/lookup?*", lambda r:r.fulfill(status=502,json={}))
        p.route("**/api/catalog/search?*", lambda r:r.fulfill(status=502,json={}))
        self.second.locator("summary").click()
        self.second.locator(".drop-picker input").fill("missing")
        expect(self.second.locator(".drop-matches")).to_contain_text("unavailable")
        expect(self.second.locator(".drop-chip")).to_have_text("ID 99")
        self.settings.get_by_role("button",name="Save changes").click()
        expect(p.locator("#settingsStatus")).to_have_text("No changes to save.")
        self.assertEqual(self.posts, [])
