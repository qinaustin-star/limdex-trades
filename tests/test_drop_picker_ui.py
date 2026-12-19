"""Click and keyboard coverage for the six independent settings pickers."""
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
        self.rows = [{"id": 101, "name": "Blue Crown"}, {"id": 158380697314856, "name": "Happy Face", "acronym": "HF", "search_aliases": ["sshf"]},
                     {"id": 202, "name": "Long <name> " * 18, "acronym": "101"}, {"id": "unsafe", "name": "Invalid"}]
        def save(route):
            if route.request.method == "GET":
                route.fulfill(json=self.cfg)
                return
            patch = route.request.post_data_json
            self.posts.append(deepcopy(patch))
            for key, changes in patch.items():
                if key == "finders":
                    for mode, values in changes.items():
                        self.cfg[key][mode].update(values)
                else:
                    self.cfg[key].update(changes)
            route.fulfill(json={"ok": True})
        p = self.page
        p.route("**/api/config?full=1", lambda r:r.fulfill(json=self.cfg))
        p.route("**/api/config", save)
        p.route("**/api/catalog/lookup?*", lambda r:r.fulfill(json={"rows": self.rows[:2]}))
        self.index_requests = []
        def catalog(r):
            self.index_requests.append(r.request.url)
            r.fulfill(json={"rows": self.rows})
        p.route("**/api/catalog/picker?*", catalog)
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
        expect(self.first.locator(".drop-match")).to_have_count(1)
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
        self.first.get_by_role("button", name="+1 more").click()
        expect(self.first.locator(".drop-chip")).to_have_count(2)
        self.assertTrue(self.first.evaluate("el=>el.scrollWidth <= el.clientWidth + 1"))
        self.assertEqual(p.locator(".drop-picker name").count(), 0)
        search.fill("happy")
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
        p.route("**/api/catalog/picker?*", lambda r:r.fulfill(status=502,json={}))
        self.second.locator("summary").click()
        self.second.locator(".drop-picker input").fill("missing")
        expect(self.second.locator(".drop-matches")).to_contain_text("unavailable")
        expect(self.second.locator(".drop-chip")).to_have_text("ID 99")
        self.settings.get_by_role("button",name="Save changes").click()
        expect(p.locator("#settingsStatus")).to_have_text("No changes to save.")
        self.assertEqual(self.posts, [])

    def test_offline_exact_id_is_selectable_and_survives_save(self):
        self.page.route("**/api/catalog/picker?*", lambda r:r.fulfill(status=502,json={}))
        self.second.locator("summary").click()
        search = self.second.locator(".drop-picker input")
        search.fill("158380697314856")
        expect(self.second.locator(".drop-match")).to_have_text("ID 158380697314856")
        search.press("Enter")
        for query in ("99", "158380697314856"):
            search.fill(query)
            search.press("Enter")
            expect(search).to_have_value("")
        search.fill("9007199254740993")
        search.press("Enter")
        expect(self.page.locator("#settingsStatus")).to_have_text("Invalid item ID.")
        search.press("Escape")
        self.settings.get_by_role("button", name="Save changes").click()
        expect(self.page.locator("#settingsStatus")).to_have_text("Saved.")
        self.assertEqual(self.posts, [{"routility_drop_detection":{"drop_whitelist":[99,158380697314856]}}])

    def test_numeric_enter_is_exact_unless_a_result_is_chosen(self):
        search = self.first.locator(".drop-picker input")
        result = self.first.locator(".drop-match").first
        expect(self.first.locator(".drop-chip")).to_have_text("Blue Crown")
        for query in ("101", "15838", "15838"):
            search.fill(query)
            # 101 is already selected but also an acronym for a different item.
            expect(result).to_contain_text("Long" if query == "101" else "Happy Face")
            search.press("Enter")
            expect(search).to_have_value("")
        search.fill("101")
        search.press("ArrowDown")
        expect(result).to_be_focused()
        self.page.keyboard.press("Enter")
        search.fill("15838")
        result.click()
        self.settings.get_by_role("button", name="Save changes").click()
        expect(self.page.locator("#settingsStatus")).to_have_text("Saved.")
        self.assertEqual(self.posts, [{"drop_detection": {"drop_whitelist": [101, 15838, 202, 158380697314856]}}])

    def test_all_finders_share_one_index_and_persist_independent_lists(self):
        expect(self.first.locator(".drop-chip")).to_have_text("Blue Crown")
        self.first.locator("summary").click()
        self.assertEqual(self.settings.locator(".drop-picker").count(), 6)
        expected = {}
        for mode, title in (("combo", "Downgrade"), ("upgrade", "Upgrade")):
            group = self.settings.locator("details").filter(has_text=title)
            group.locator("summary").click()
            excluded = group.locator("#set_finders_" + mode + "_blacklisted_ids")
            included = group.locator("#set_finders_" + mode + "_whitelisted_ids")
            excluded.fill("101")
            expect(group.locator(".drop-match").first).to_have_text("Blue Crown")
            excluded.press("Enter")
            included.fill("ss")
            included.fill("ssHF")
            expect(group.locator(".drop-match")).to_have_text("Happy Face")
            included.press("Enter")
            expected[mode] = {"blacklisted_ids": [101], "whitelisted_ids": [158380697314856]}
            group.locator("summary").click()
        self.assertEqual([url.split("=")[-1] for url in self.index_requests], ["rolimons", "finders"])
        self.settings.get_by_role("button", name="Save changes").click()
        expect(self.page.locator("#settingsStatus")).to_have_text("Saved.")
        self.assertEqual(self.posts, [{"finders": expected}])
        self.page.keyboard.press("Escape")
        self.open()
        self.first.locator("summary").click()
        group.locator("summary").click()
        expect(group.locator(".drop-chip")).to_have_text(["Blue Crown", "Happy Face"])

    def test_paste_bulk_ids_keep_unknowns_reject_invalid_and_collapse(self):
        search = self.first.locator(".drop-picker input")
        def paste(data):
            search.evaluate("""(input, text) => {
              const clipboardData = new DataTransfer();
              clipboardData.setData("text/plain", text);
              input.dispatchEvent(new ClipboardEvent("paste", {clipboardData, bubbles:true, cancelable:true}));
            }""", data)
        paste("101, 158380697314856, 101; 202\n55 66")
        self.first.get_by_role("button", name="+2 more").click()
        expect(self.first.locator(".drop-chip")).to_have_count(5)
        self.first.get_by_role("button", name="Remove ID 55").click()
        self.first.get_by_role("button", name="Show less").click()
        expect(self.first.locator(".drop-chip")).to_have_count(3)
        paste("33,9007199254740993")
        expect(self.page.locator("#settingsStatus")).to_have_text("Invalid item ID.")
        self.settings.get_by_role("button", name="Save changes").click()
        expect(self.page.locator("#settingsStatus")).to_have_text("Saved.")
        self.assertEqual(self.posts, [{"drop_detection":{"drop_whitelist":[101,158380697314856,202,66]}}])

    def test_results_do_not_move_controls_or_wait_for_art(self):
        p = self.page
        self.rows.extend({"id": i, "name": "Happy " + str(i)} for i in range(1000, 1100))
        p.keyboard.press("Escape")
        self.open()
        expect(self.first.locator(".drop-chip")).to_have_text("Blue Crown")
        p.route("**/api/catalog/lookup?*", lambda r:r.abort())
        for width in (1200, 390, 320):
            p.set_viewport_size({"width":width, "height":610})
            search = self.first.locator(".drop-picker input")
            search.scroll_into_view_if_needed()
            before = self.first.bounding_box()["height"]
            search.fill("Happy")
            expect(self.first.locator(".drop-match")).to_have_count(20)
            self.assertEqual(before, self.first.bounding_box()["height"])
            rect = self.first.locator(".drop-matches").bounding_box()
            self.assertTrue(0 <= rect["y"] < rect["y"] + rect["height"] <= 610)
            self.assertTrue(0 <= rect["x"] < rect["x"] + rect["width"] <= width)
            search.press("Escape")

    def test_async_thumbnail_does_not_shift_name_or_remove_control(self):
        self.page.keyboard.press("Escape")
        art = "/static/item-badges/rare.png"
        self.page.route("**/api/catalog/lookup?*", lambda r:r.fulfill(json={
            "rows": [{"id": 101, "image_url": art}]}))
        self.open()
        chip = self.first.locator(".drop-chip")
        expect(chip).to_have_text("Blue Crown")
        expect(chip.locator("img")).to_have_count(1)
        self.assertTrue(chip.evaluate("""button=>{
            const measure = () => [button.querySelector("span"), button.querySelector("svg")]
              .map(el=>el.getBoundingClientRect().left).join(",");
            const after = measure();
            button.querySelector("img").remove();
            return measure() === after;
        }"""))
