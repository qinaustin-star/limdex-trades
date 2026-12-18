"""Offline UI checks: compact Review cells and disclosed diagnostics."""
import os
import re
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright
from tests.offline_badge_ui import app


GENERATION = {
    "basis": "rolimons_value", "unit": "value", "itemdetails_fetched_at": 100,
    "drop_detection": {"state": "applied", "checked_count": 137,
                       "eligible_count": 137, "best_prices_fetched_at": 200},
}
UPGRADE = {
    "group_name": "Long upgrade comparison", "give_ids": [101, 101], "get_id": 202,
    "give_names": ["An exceptionally long <fixture> item", "An exceptionally long <fixture> item"],
    "get_name": "Rare only", "give_value": 20000, "get_value": 21000,
    "give_rap": 18500, "get_rap": 19200, "overpay_pct": .05,
    "avg_demand": 3.2, "robux_added": 100, "generation": GENERATION,
}
DOWNGRADE = {
    "base_id": 202, "group_name": "USD downgrade", "item_ids": [101, 101], "size": 2,
    "base_name": "Rare only", "item_names": ["Fixture", "Fixture"],
    "anchor_value": "1.25", "total_value": "1.50", "give_rap": 400,
    "get_rap": 500, "overpay_pct": .2, "avg_demand": 2,
    "generation": {**GENERATION, "basis": "routility_usd", "unit": "usd"},
}


class CompactReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.client = app.test_client()
        self.page = self.browser.new_page(viewport={"width": 1440, "height": 960},
                                          reduced_motion="reduce")
        self.page.set_default_timeout(4000)
        self.generation = GENERATION
        self.queued = []

        def serve(route):
            url = urlsplit(route.request.url)
            if url.hostname != "review.test":
                route.abort()
            elif url.path == "/api/upgrade/generate":
                route.fulfill(json={"results": [{**UPGRADE, "generation": self.generation}],
                                    "generation": self.generation})
            elif url.path == "/api/combo/generate":
                route.fulfill(json={"results": [DOWNGRADE], "generation": DOWNGRADE["generation"]})
            elif url.path == "/api/queue" and route.request.method == "POST":
                self.queued = route.request.post_data_json["contributions"]
                route.fulfill(json={"contributions": self.queued, "queue": [], "revision": 1})
            else:
                response = self.client.open(
                    url.path + ("?" + url.query if url.query else ""),
                    method=route.request.method, data=route.request.post_data,
                    content_type=route.request.headers.get("content-type"))
                route.fulfill(status=response.status_code, body=response.data,
                              content_type=response.content_type)
                response.close()

        self.page.route("**/*", serve)
        self.page.goto("http://review.test/")
        # Startup loads config/workspace and then starts an inventory refresh.
        # Let those real fixture responses settle before a test replaces rows
        # or prices; otherwise a late startup response can overwrite its data.
        self.page.wait_for_function("!document.documentElement.hasAttribute('data-booting')")
        self.page.wait_for_load_state("networkidle")
        self.page.evaluate("""async () => {
          state.userId=77;await loadInventory({force:true});
          $('upRobux').value='100';$('upRobuxGroup').value='100';
        }""")
        self.page.evaluate("() => document.fonts.ready")

    def tearDown(self):
        self.page.close()

    def review_action(self,index,label):
        self.page.get_by_role('button',name=f'Actions for Review trade {index}',exact=True).click()
        self.page.get_by_role('menu',name='Review trade actions').get_by_role('menuitem',name=label,exact=True).click()

    def generate(self):
        self.page.evaluate("async () => {await runUpgrade();show(3);}")

    def test_data_credit_is_single_fixed_link_on_each_workspace_and_pricing_dialog(self):
        page = self.page
        link = page.get_by_role("link", name="Data from RoUtility", exact=True)

        def check_credit():
            self.assertEqual(link.count(), 1)
            self.assertEqual(link.get_attribute("href"), "https://routility.io/")
            self.assertEqual(link.get_attribute("target"), "_blank")
            self.assertEqual(link.get_attribute("rel"), "noopener noreferrer")
            self.assertEqual(link.get_attribute("referrerpolicy"), "no-referrer")
            self.assertEqual(link.inner_text(), "")
            self.assertIsNone(link.get_attribute("title"))
            logo = link.locator("img")
            self.assertEqual(logo.get_attribute("src"), "/static/routility.png")
            self.assertTrue(logo.evaluate("async img => {await img.decode(); return img.width === 16 && img.height === 16}"))
            self.assertTrue(link.evaluate("""a => {
              const r = a.getBoundingClientRect();
              return r.width >= 24 && r.height >= 24 &&
                document.elementFromPoint(r.x + r.width/2, r.y + r.height/2) === a;
            }"""))

        for step in (1, 2, 3, 4, 1):
            page.evaluate("n => show(n)", step)
            check_credit()
        page.evaluate("""toggleSel('101',document.querySelector('#downCards [data-asset="101"]'))""")
        check_credit()
        page.locator("#comboBasis").press("Shift+Tab")
        self.assertTrue(link.evaluate("a => a === document.activeElement"))
        page.evaluate("closeTargets(); addCustomTrade()")
        for width in (320, 900):
            page.set_viewport_size({"width": width, "height": 600})
            panel = page.locator("#customModal .custom-scroll")
            panel.evaluate("node => node.scrollTop = node.scrollHeight")
            check_credit()
            self.assertTrue(page.locator("#cSubmit").evaluate("""b => {
              const r=b.getBoundingClientRect();
              return r.top >= 0 && r.bottom <= innerHeight;
            }"""))

    def test_active_step_and_view_share_one_fill_and_completed_steps_are_neutral(self):
        self.page.evaluate("show(4)")
        for theme in ("dark", "light"):
            self.page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
            colors = self.page.evaluate("""() => {
              const fill = selector => getComputedStyle(document.querySelector(selector)).backgroundColor;
              return {active:fill(".step-tab.active .step-dot"), view:fill(".viewtoggle button.on"),
                done:fill(".step-tab.done .step-dot"), primary:fill("#cSubmit"), card:fill(".viewtoggle")};
            }""")
            self.assertEqual(colors["active"], colors["primary"], theme)
            self.assertEqual(colors["view"], colors["primary"], theme)
            self.assertEqual(colors["done"], colors["card"], theme)

    def test_custom_trade_shows_both_sides_at_compact_desktop_sizes(self):
        page = self.page
        page.evaluate("addCustomTrade(); customOffer=['101']; customReq=['202']; renderCustomTrade()")
        for width in (360, 375, 767, 768, 800, 900, 901, 960, 1140, 1440):
            with self.subTest(width=width):
                page.set_viewport_size({"width": width, "height": 540})
                self.assertTrue(page.evaluate("""() => {
                  const panel = document.querySelector("#customModal .custom-scroll");
                  const area = panel.getBoundingClientRect();
                  const left = $("cOfferStation").getBoundingClientRect();
                  const right = $("cReqStation").getBoundingClientRect();
                  const together = innerWidth >= 768 ? left.top === right.top && left.right < right.left
                                                     : left.bottom < right.top;
                  return together &&
                    left.top >= area.top && right.bottom <= area.bottom &&
                    panel.scrollWidth <= panel.clientWidth && $("cSubmit").getBoundingClientRect().bottom <= innerHeight;
                }"""))
        page.evaluate("customArm('request', 1)")
        page.locator("#cSearchGrid .invcard").first.wait_for()
        for width in (320, 360, 375, 767, 768, 900, 960):
            page.set_viewport_size({"width": width, "height": 600})
            self.assertTrue(page.locator("#customModal .custom-scroll").evaluate(
                "panel => panel.scrollWidth <= panel.clientWidth"), width)

    def test_slot_cancel_and_remove_preserve_the_active_side(self):
        self.page.evaluate("addCustomTrade()")
        self.page.locator("#cOfferSlots .slot").first.click()
        self.page.locator("#cReqStation h4").click()
        self.page.locator("#cOfferSlots").get_by_text("SELECT",exact=True).click()
        self.assertEqual(self.page.evaluate("customFocusSide"),"request")
        self.assertIsNone(self.page.evaluate("customArmed"))
        self.page.evaluate("customOffer=['101'];renderCustomTrade()")
        self.page.locator("#cOfferSlots .slot").first.click()
        self.assertEqual(self.page.evaluate("customFocusSide"),"request")
        self.assertIsNone(self.page.evaluate("customOffer[0]"))

    def generate_mixed(self):
        self.generate()
        self.page.evaluate("""async () => {
          const scope='downgrade:202:routility_usd';
          await generateComboProvider({anchor:'202',basis:'routility_usd',targets:{2:'1.50'},
            generationSettings:{}},scope,PricingState.beginRun(state.pricing,scope));
          customCache['202']={id:'202',name:'Rare only',value:500,rap:400};
          customOffer=['101'];customReq=['202'];$('cName').value='Custom <fixture>';
          $('cRobux').value='50';$('cReqRobux').value='25';renderCustomTotals();saveCustomTrade();show(3);
        }""")

    def test_clear_menu_by_trade_type_preserves_other_types_and_queue(self):
        self.generate_mixed()
        self.page.evaluate("""()=>{
          const originals=state.pricing.resultContributions;
          window.clearFixture=originals.flatMap(entry=>entry.path==='custom'?[entry]:
            PRICING_BASES.map(basis=>({...entry,contributionId:entry.path+'-'+basis,
              scope:entry.path+':'+basis,generation:{...entry.generation,basis}})));
          window.queueFixture=JSON.stringify(clearFixture);
        }""")
        for path,label in [('downgrade','Downgrades'),('upgrade','Upgrades')]:
            self.page.evaluate("""()=>{
              state.pricing.resultContributions=structuredClone(clearFixture);
              state.pricing.queueContributions=JSON.parse(queueFixture);
              for(const basis of PRICING_BASES){
                Object.assign(PricingState.inputsFor(state.pricing,basis),{selected:['101'],ran_upgrades:true});
                PricingState.beginRun(state.pricing,'downgrade:101:'+basis);
                PricingState.beginRun(state.pricing,'upgrade:'+basis);
              }
              state.results=PricingState.visible(state.pricing.resultContributions);renderReview();
            }""")
            self.page.locator('#clearReviewMenu summary').click()
            self.page.locator('#clearReviewMenu').get_by_role('button',name=label,exact=True).click()
            self.page.get_by_role('button',name='Clear',exact=True).click()
            self.page.wait_for_function("path=>state.pricing.resultContributions.every(e=>e.path!==path)",arg=path)
            result=self.page.evaluate("""path=>({
              remaining:state.pricing.resultContributions.map(e=>e.path),
              queue:JSON.stringify(state.pricing.queueContributions),
              tokens:Object.keys(state.pricing.runTokens),
              inputs:PRICING_BASES.map(b=>PricingState.inputsFor(state.pricing,b)),
              menuOpen:$('clearReviewMenu').open
            })""",path)
            self.assertNotIn(path,result['remaining'])
            self.assertEqual(result['remaining'].count('custom'),1)
            other='upgrade' if path=='downgrade' else 'downgrade'
            self.assertEqual(result['remaining'].count(other),3)
            self.assertEqual(result['queue'],self.page.evaluate('queueFixture'))
            self.assertFalse(any(key.startswith(path+':') for key in result['tokens']))
            self.assertEqual(sum(key.startswith(other+':') for key in result['tokens']),3)
            self.assertFalse(result['menuOpen'])
            for inputs in result['inputs']:
                self.assertEqual(inputs['selected'],[] if path=='downgrade' else ['101'])
                self.assertEqual(inputs['ran_upgrades'],path=='downgrade')

    def test_review_stats_share_columns_in_both_themes_and_narrow_windows(self):
        self.generate_mixed()
        for width in (1440,375):
            for theme in ("dark","light"):
                self.page.set_viewport_size({"width":width,"height":960})
                self.page.evaluate("t=>document.documentElement.dataset.theme=t",theme)
                geometry=self.page.locator('#reviewList .review-cell').evaluate_all("""cards=>cards.map(card=>{
                  const stats=[...card.querySelectorAll('.review-stat')].map(el=>el.querySelector('dd').getBoundingClientRect());
                  return {overflow:card.scrollWidth>card.clientWidth,left:Math.abs(stats[0].left-stats[1].left),
                    right:Math.abs(stats[0].right-stats[1].right),font:parseFloat(getComputedStyle(card.querySelector('dd')).fontSize)};
                })""")
                self.assertTrue(all(not row['overflow'] and row['left']<1 and row['right']<1 and row['font']>=12 for row in geometry),geometry)
                self.assertTrue(self.page.locator('#reviewScroll').evaluate('el=>el.scrollWidth<=el.clientWidth'))

    def test_success_has_no_generation_details_but_retains_provenance(self):
        self.generate()
        self.assertEqual(self.page.locator("#upgradeNote").inner_text(), "")
        self.assertNotIn("is-generating", self.page.locator("#upgradeBtn").get_attribute("class"))
        self.assertNotIn("generation-complete", self.page.locator("#upgradeBtn").get_attribute("class"))
        self.page.evaluate("show(1)")
        self.page.locator("#downCards .card").first.click()
        self.page.locator("#t2").fill("1200")
        self.page.locator("#comboGenBtn").click()
        self.page.wait_for_function("!$('comboGenBtn').disabled")
        self.assertEqual(self.page.locator("#comboNote").inner_text(), "")
        for prefix in ("upgrade", "review"):
            details = self.page.locator(f"#{prefix}GenerationDetails")
            self.assertFalse(details.is_visible())
            self.assertNotIn("snapshot", self.page.locator("#reviewList").inner_text())
        self.assertEqual(self.page.get_by_text("Generation details",exact=True).count(),0)
        self.assertEqual(self.page.evaluate(
            "state.results[0].generation.drop_detection.checked_count"),137)

    def test_comparisons_stay_one_row_and_support_search_rename_remove_and_queue(self):
        self.generate_mixed()
        rows = self.page.locator("#reviewList .trade-row")
        self.assertEqual(rows.count(), 3)
        labels=rows.first.locator('dt').all_text_contents()
        self.assertEqual(labels,['Value','RAP'])
        self.assertIn('Overpay',rows.first.inner_text());self.assertIn('Avg demand',rows.first.inner_text())
        self.assertTrue(rows.first.get_by_role('group',name=re.compile('^Give:')).count())
        self.assertIn("20,000", rows.nth(0).inner_text())
        self.assertIn("21,000", rows.nth(0).inner_text())
        self.assertIn("100", rows.nth(0).inner_text())
        self.assertIn("$1.25", rows.nth(1).inner_text())
        self.assertIn("$1.50", rows.nth(1).inner_text())
        self.assertIn("50", rows.nth(2).inner_text())
        self.assertIn("25", rows.nth(2).inner_text())
        review_icons = self.page.locator("#reviewList .queue-money img")
        self.assertEqual(review_icons.count(), 3)
        self.page.wait_for_function("""() => [...document.querySelectorAll('#reviewList .robux-icon')]
            .every(icon => icon.complete && icon.naturalWidth > 0 && icon.alt === 'Robux')""")
        self.assertEqual(self.page.locator("#customModal .robux-amount").all_text_contents(), ["50", "25"])
        self.assertEqual(self.page.get_by_role("button", name="Details", exact=True).count(), 0)
        self.review_action(1,"Edit")
        self.assertTrue(self.page.locator("#customModal").is_visible())
        self.assertEqual(self.page.evaluate("customOffer.length"), 2)
        self.assertEqual(self.page.evaluate("state.results.length"), 3)
        self.page.locator("#customModal").get_by_role("button", name="Cancel", exact=True).click()
        for icon in review_icons.all():
            offset = icon.evaluate("""el=>{
              const a=el.getBoundingClientRect(),b=el.parentElement.getBoundingClientRect();
              return Math.abs((a.top+a.bottom)/2-(b.top+b.bottom)/2);
            }""")
            self.assertLessEqual(offset, 1)
        self.assertNotIn("R$", self.page.locator("#reviewList").inner_text())
        self.assertIn("A deliberately long fixture",
                      rows.nth(2).locator(".queue-side").first.get_attribute("aria-label"))
        self.assertEqual(self.page.locator("#reviewList fixture").count(), 0)
        self.assertGreater(self.page.locator("#reviewList .item-badge").count(), 0)
        for width in (1440, 375):
            for theme in ("dark", "light"):
                with self.subTest(width=width, theme=theme):
                    self.page.set_viewport_size({"width": width, "height": 960})
                    self.page.evaluate("t => document.documentElement.dataset.theme=t", theme)
                    geometry = rows.evaluate_all("""rows=>rows.map(row=>({height:row.getBoundingClientRect().height,
                      overflow:row.scrollWidth>row.clientWidth,stats:row.querySelectorAll('.review-stat').length}))""")
                    self.assertTrue(all(row['height']<=175 and not row['overflow'] and row['stats']==2 for row in geometry),geometry)
                    self.assertTrue(self.page.locator('#reviewScroll').evaluate('el=>el.scrollWidth<=el.clientWidth'))
                    screenshots = os.environ.get("REVIEW_SCREENSHOT_DIR")
                    if screenshots:
                        self.page.screenshot(path=str(Path(screenshots) / f"review-{width}-{theme}.png"))
        self.page.set_viewport_size({"width": 1440, "height": 960})
        rows.nth(0).locator("input.rn").fill("Renamed fixture")
        self.assertEqual(self.page.evaluate("state.results[0].group_name"), "Renamed fixture")
        search = self.page.locator("#reviewSearch")
        search.fill("exceptionally")
        self.assertEqual(self.page.locator("#reviewList .trade-row:visible").count(), 1)
        search.fill("<nonexistent>")
        self.assertTrue(self.page.locator("#reviewNoMatch").is_visible())
        self.assertEqual(self.page.locator("#reviewNoMatch nonexistent").count(), 0)
        search.fill("")
        self.review_action(2,"Remove")
        self.assertEqual(rows.count(), 2)
        self.page.get_by_role("button", name="Next", exact=True).click()
        self.page.locator("#v4").wait_for(state="visible")
        self.assertEqual(len(self.queued), 2)
        self.assertEqual(self.queued[0]["payload"],
                         {"get_id": 202, "give_ids": [101, 101], "robux_added": 100})
        self.assertEqual(self.queued[1]["payload"],
                         {"offer": {"101": 1}, "require": {"202": 1},
                          "offer_robux": 50, "require_robux": 25})

    def test_edit_updates_the_original_trade_and_hydrates_request_image(self):
        self.page.route("**/api/catalog/lookup", lambda route: route.fulfill(json={"rows":[
            {"id":"202","name":"Rare only","value":500,"rap":400,
             "image_url":"/static/item-badges/rare.png"}]}))
        self.generate()
        self.review_action(1,"Edit")
        self.page.wait_for_function("customCache['202'].image_url")
        self.assertEqual(self.page.locator("#cReqSlots .slot-art > img").get_attribute("src"),
                         "/static/item-badges/rare.png")
        original_id=self.page.evaluate("state.results[0].contributionId")
        self.page.locator("#cName").fill("Edited original")
        self.page.locator("#cSubmit").click()
        self.assertEqual(self.page.evaluate("state.results.length"),1)
        self.assertEqual(self.page.evaluate("state.results[0].contributionId"),original_id)
        self.assertEqual(self.page.evaluate("state.results[0].group_name"),"Edited original")

    def test_back_restores_staged_trades_to_review_without_duplicates(self):
        saved=[]
        def queue(route):
            nonlocal saved
            if route.request.method=="POST": saved=route.request.post_data_json['contributions']
            route.fulfill(json={"contributions":saved,"queue":saved,"revision":1})
        self.page.route("**/api/queue",queue)
        self.generate()
        self.page.evaluate("async()=>await queueAll()")
        self.assertEqual(len(saved),1)
        self.page.locator("#sendBack").click()
        self.page.wait_for_function("$('v3').classList.contains('active')")
        self.assertEqual(saved,[])
        self.assertEqual(self.page.evaluate("state.results.length"),1)
        self.page.evaluate("async()=>await queueAll()")
        self.assertEqual(len(saved),1)

    def test_generation_indicator_is_gray_and_only_visible_while_busy(self):
        self.page.evaluate("setGenBusy(true)")
        self.assertIn("is-generating",self.page.locator("#upgradeBtn").get_attribute("class"))
        self.assertEqual(self.page.locator("#upgradeBtn").get_attribute("aria-busy"),"true")
        self.page.evaluate("setGenBusy(false);generationComplete('upgradeBtn')")
        self.assertNotIn("is-generating",self.page.locator("#upgradeBtn").get_attribute("class"))
        self.assertNotIn("generation-complete",self.page.locator("#upgradeBtn").get_attribute("class"))

    def test_send_ui_has_no_debug_or_duplicate_queue_controls(self):
        self.page.evaluate("show(4)")
        for label in ("Dry run","Log","Clear queued","Restart wizard","Queued trades"):
            self.assertEqual(self.page.get_by_text(label,exact=True).count(),0)
        self.assertTrue(self.page.locator("#sendBack").is_visible())
        self.page.evaluate("$('sendOptions').open=true")
        self.assertEqual(self.page.locator(".run-limits label").last.inner_text(),"Count history towards the cap")

    def test_incomplete_drop_detection_stays_visible_outside_details(self):
        self.generation = {**GENERATION, "drop_detection": {
            "state": "incomplete", "reason": "Missing best prices", "checked_count": 1,
            "eligible_count": 2, "missing_best_price_count": 1}}
        self.generate()
        self.page.evaluate("$('ddWarnModal').classList.remove('open')")
        warning = self.page.locator("#reviewGenerationWarning")
        self.assertTrue(warning.is_visible())
        self.assertIn("incomplete", warning.inner_text().lower())
        self.assertIn("Missing best prices", warning.inner_text())
        self.assertFalse(self.page.locator("#reviewGenerationDetails").is_visible())
        self.generation = GENERATION
        self.generate()
        self.assertFalse(warning.is_visible())

    def test_success_from_another_provider_does_not_hide_an_incomplete_provider(self):
        self.generation = {**GENERATION, "drop_detection": {
            "state": "incomplete", "reason": "Missing Rolimons prices"}}
        self.generate()
        self.page.evaluate("$('ddWarnModal').classList.remove('open')")
        self.generation = {**GENERATION, "basis": "routility_value"}
        self.page.evaluate("async () => {await runUpgrade(false,'routility_value');show(2);}")
        warning = self.page.locator("#upgradeGenerationWarning")
        self.assertTrue(warning.is_visible())
        self.assertIn("Missing Rolimons prices", warning.inner_text())
        self.generation = GENERATION
        self.page.evaluate("() => runUpgrade(false,'rolimons_value')")
        self.assertFalse(warning.is_visible())
        self.page.get_by_role("button", name="Clear upgrades", exact=True).click()
        self.page.get_by_role("dialog").get_by_role("button", name="Clear", exact=True).click()
        self.page.wait_for_function("!state.results.some(x=>x.path==='upgrade')")
        self.assertFalse(self.page.locator("#upgradeGenerationDetails").is_visible())

    def test_custom_names_and_flags_survive_opening_the_next_custom_editor(self):
        self.page.evaluate("""() => {
          addCustomTrade();customOffer=['101'];customReq=['900'];
          customCache['900']={id:'900',name:'Unowned requested item',badges:['rare']};
          $('cName').value='First custom';saveCustomTrade();
          addCustomTrade();closeCustomTrade();show(3);
        }""")
        get = self.page.locator("#reviewList .queue-side").nth(1)
        self.assertIn("Unowned requested item", get.get_attribute("aria-label"))
        get.locator('[data-loop-item]').hover()
        self.page.locator('#reviewItemInfo').wait_for(state='visible')
        self.assertEqual(self.page.locator('#reviewItemInfo [data-info=name]').inner_text(),'Unowned requested item')
        self.assertEqual(self.page.locator('#reviewItemInfo [data-badge=rare]').count(),1)


if __name__ == "__main__":
    unittest.main()
