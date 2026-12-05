"""Offline real-browser regressions for the user's queued screenshot feedback."""
import os
from pathlib import Path
import unittest
from tests import test_compact_review as review


class LayoutRepairsTests(unittest.TestCase):
    setUpClass = classmethod(review.CompactReviewTests.setUpClass.__func__)
    tearDownClass = classmethod(review.CompactReviewTests.tearDownClass.__func__)
    def setUp(self):
        review.CompactReviewTests.setUp(self)
        self.page.emulate_media(reduced_motion="reduce")
    tearDown = review.CompactReviewTests.tearDown
    generate = review.CompactReviewTests.generate
    generate_mixed = review.CompactReviewTests.generate_mixed

    def test_provider_retry_is_hidden_until_prices_fail(self):
        self.page.evaluate("loadPricingCatalog()")
        self.assertTrue(self.page.locator('#pricingRetry').is_hidden())
        self.assertTrue(self.page.locator('#upgradePricingRetry').is_hidden())
        self.page.route('**/api/pricing/catalog', lambda r:r.fulfill(status=503,json={'error':'Offline fixture'}))
        self.page.evaluate("loadPricingCatalog()")
        self.assertTrue(self.page.locator('#pricingRetry').is_visible())
        self.assertTrue(self.page.locator('#pricingStatus').is_visible())
        self.page.unroute('**/api/pricing/catalog')
        self.page.evaluate("loadPricingCatalog()")
        self.assertTrue(self.page.locator('#pricingRetry').is_hidden())
        self.assertTrue(self.page.locator('#upgradePricingRetry').is_hidden())

    def long_inventory(self):
        self.page.evaluate("""()=>{
          const original=state.inv[0];
          state.inv=Array.from({length:42},(_,n)=>({...original,asset_id:String(10000+n),
            ccid:'layout-'+n,idx:n,name:'Long fixture item '+n,is_on_hold:false}));
          state.gate=state.inv;renderCards();renderGrid('sendStrip');
        }""")

    def test_inventory_has_seven_columns_and_three_visible_rows_in_a_tall_window(self):
        width, height = 1440, 1400
        self.page.set_viewport_size({"width": width, "height": height})
        self.long_inventory()
        bodies = []
        for step, grid_id in ((4, "#sendStrip"),):
            self.page.evaluate("n => show(n)", step)
            if step == 4:
                self.page.locator("#vtInventory").click()
            grid = self.page.locator(grid_id)
            columns = grid.evaluate("el => getComputedStyle(el).gridTemplateColumns.split(' ').length")
            self.assertEqual(columns, 7)
            scroll = grid if step == 1 else self.page.locator("#sendInventory")
            self.assertTrue(scroll.evaluate("el => el.scrollHeight > el.clientHeight"))
            visible = grid.evaluate("""el => {
                const viewport = (el.closest('#sendInventory') || el).getBoundingClientRect();
                return [...el.querySelectorAll('.card')].filter(card => {
                    const bounds = card.getBoundingClientRect();
                    return bounds.top >= viewport.top - 1 && bounds.bottom <= viewport.bottom + 1;
                }).length;
            }""")
            self.assertEqual(visible, columns * 3)
            art = grid.locator(".cimg").first.bounding_box()
            self.assertGreaterEqual(art["width"], 80)
            self.assertGreaterEqual(art["height"], 40)
            self.assertTrue(grid.locator(".cname").first.evaluate("el => el.scrollHeight <= el.clientHeight"))
            bodies.append(grid.locator(".card .cbody").first.inner_html())
        self.page.evaluate("show(1)")
        button=self.page.locator("#v1").get_by_role("button",name="Next",exact=True)
        self.assertLessEqual(button.bounding_box()["y"]+button.bounding_box()["height"],height)
        self.page.locator("#downCards").evaluate("e=>e.scrollTop=e.scrollHeight")
        button.click()
        self.assertTrue(self.page.locator("#v2").is_visible())
        table = self.page.locator("table.inv")
        for column in (1, 2, 3, 4):
            header = table.locator("th").nth(column)
            cell = table.locator("tbody tr").first.locator("td").nth(column)
            for element in (header, cell):
                self.assertEqual(element.evaluate("el => getComputedStyle(el).textAlign"), "left")

    def test_upgrade_basis_preserves_table_geometry_and_scroll(self):
        self.long_inventory()
        self.page.evaluate("""() => {
          show(2);
          quickCfg={...quickCfg,pricing:{...quickCfg?.pricing,robux_conversion:{enabled:false}}};
          state.pricingCatalog={'10000':{value:245000,usd:'12.50',usd_available:true}};
          PricingState.inputsFor(state.pricing,'routility_usd').upgrade.robux=100;
          for(const [basis,value] of [['rolimons_value','1000'],['routility_value','245000'],['routility_usd','12.50']]){
            PricingState.setOverride(state.pricing,basis,'10000',value);
          }
        }""")
        self.page.locator("#v2").evaluate(
            "el => Promise.all(el.getAnimations().map(animation => animation.finished))")
        snapshot = """() => {
          const scroll=document.querySelector('#v2 .inventory-scroll');
          const rect=el=>{
            const {x,y,width,height}=el.getBoundingClientRect();
            return [x,y,width,height].map(n=>Math.round(n));
          };
          return {scroll:scroll.scrollTop, viewport:rect(scroll),
            columns:[...$('invBody').rows[0].cells].map(rect)};
        }"""
        for width in (760, 1440):
            with self.subTest(width=width):
                self.page.set_viewport_size({"width": width, "height": 960})
                self.page.evaluate("""() => {
                  setUpgradeBasis('rolimons_value');
                  document.querySelector('#v2 .inventory-scroll').scrollTop=125;
                  window.firstUpgradeRow=$('invBody').rows[0];
                }""")
                before = self.page.evaluate(snapshot)
                self.assertEqual(before["scroll"], 125)
                for value in ('245000', '12.50', '1000'):
                    self.page.evaluate("rotateGenerationBasis('upgrade')")
                    self.assertEqual(self.page.locator("#invBody input.val").first.input_value(), value)
                    self.assertEqual(self.page.evaluate(snapshot), before)
                    self.assertTrue(self.page.evaluate("firstUpgradeRow===$('invBody').rows[0]"))
                self.assertTrue(self.page.locator("#upRobuxClear").is_hidden())

    def test_source_selector_width_and_alignment_stay_fixed(self):
        snapshot = """button => {
          const box=button.getBoundingClientRect();
          const icon=button.querySelector('img').getBoundingClientRect();
          const label=button.querySelector('span').getBoundingClientRect();
          return {width:box.width, iconSize:[icon.width,icon.height],
            verticalOffset:(icon.top+icon.bottom-box.top-box.bottom)/2,
            groupOffset:(icon.left+label.right-box.left-box.right)/2,
            leftInset:icon.left-box.left, rightInset:box.right-label.right};
        }"""
        selectors = (
            ("#displayBasis", "updateBasisIcon('displayBasis', basis)", ("rolimons_value", "routility_value")),
            ("#upgradeBasis", "setUpgradeBasis(basis)", ("rolimons_value", "routility_value", "routility_usd")),
            ("#comboBasis", "setComboBasis(basis)", ("rolimons_value", "routility_value", "routility_usd")),
        )
        for selector, select, bases in selectors:
            if selector == "#upgradeBasis":
                self.page.evaluate("show(2)")
            elif selector == "#comboBasis":
                self.page.evaluate("""show(1); toggleSel('101', document.querySelector('#downCards [data-asset="101"]'));""")
                self.page.locator("#targetModal .modal").evaluate(
                    "el => Promise.all(el.getAnimations().map(animation => animation.finished))")
            sizes = []
            for basis in bases:
                with self.subTest(selector=selector, basis=basis):
                    self.page.evaluate(f"basis => {select}", basis)
                    size = self.page.locator(selector).evaluate(snapshot)
                    sizes.append(size["width"])
                    self.assertEqual(size["iconSize"], [18, 18])
                    self.assertAlmostEqual(size["verticalOffset"], 0, delta=0.5)
                    self.assertAlmostEqual(size["groupOffset"], 0, delta=0.5)
                    self.assertGreaterEqual(size["leftInset"], 8)
                    self.assertGreaterEqual(size["rightInset"], 8)
            self.assertEqual(len(set(sizes)), 1)

    def test_send_cards_match_downgrade_proportions_without_empty_bodies(self):
        self.page.evaluate("""()=>{
          const original=state.inv[0];
          state.inv=Array.from({length:21},(_,n)=>({...original,asset_id:String(30000+n),
            ccid:'matched-'+n,idx:n,name:'Fixture item '+n,badges:[],is_on_hold:false}));
          state.itemBadgeMap={};state.gate=state.inv;renderCards();renderGrid('sendStrip');
        }""")
        for width,height in ((1247,787),(1440,862),(1440,1162),(2560,1400)):
            self.page.set_viewport_size({"width":width,"height":height})
            dimensions=[]
            for step,selector in ((1,'#downCards'),(4,'#sendStrip')):
                self.page.evaluate('n=>show(n)',step)
                if step==4:self.page.locator('#vtInventory').click()
                self.page.evaluate('()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))')
                grid=self.page.locator(selector)
                dimensions.append(grid.locator('.card').first.evaluate("""e=>{
                  const box=e.getBoundingClientRect(),art=e.querySelector('.cimg').getBoundingClientRect();
                  const last=e.querySelector('.crow:last-child').getBoundingClientRect();
                  return {width:box.width,height:box.height,artWidth:art.width,artHeight:art.height,
                    empty:box.bottom-last.bottom};
                }"""))
                self.assertAlmostEqual(dimensions[-1]['artWidth'],dimensions[-1]['artHeight'],delta=1)
                self.assertLessEqual(dimensions[-1]['empty'],12)
            if width==1440 and height>=1162:
                grid=self.page.locator('#sendStrip')
                self.assertTrue(grid.evaluate("e=>e.getBoundingClientRect().bottom<=document.getElementById('sendInventory').getBoundingClientRect().bottom+1"))
            for field in ('width','height','artWidth','artHeight'):
                self.assertAlmostEqual(dimensions[0][field],dimensions[1][field],delta=3,msg=(width,height,field))

    def test_downgrade_restores_square_art_without_stretching_rows(self):
        self.page.evaluate("""()=>{
          const original=state.inv[0];
          state.inv=Array.from({length:15},(_,n)=>({...original,asset_id:String(20000+n),
            ccid:'natural-'+n,idx:n,name:'Fixture item '+n,is_on_hold:false}));
          renderCards();show(1);
        }""")
        sizes=[]
        for width,height in ((1440,1162),(2560,1400)):
            self.page.set_viewport_size({"width":width,"height":height})
            grid=self.page.locator('#downCards')
            art=grid.locator('.cimg').first.bounding_box()
            self.assertAlmostEqual(art['width'],art['height'],delta=1)
            self.assertGreaterEqual(art['height'],168)
            self.assertTrue(grid.evaluate('e=>e.scrollHeight<=e.clientHeight+1'))
            sizes.append(art['height'])
        self.assertAlmostEqual(*sizes,delta=1)

    def test_review_fits_desktop_and_uses_height_with_readable_compact_names(self):
        self.generate_mixed()
        self.page.evaluate("""()=>{
          const rows=state.results;
          state.results=Array.from({length:70},(_,n)=>({...rows[n%3],contributionId:'layout-'+n}));
          renderReview();
        }""")
        for width,height in ((1198,693),(1253,803),(1440,960)):
            self.page.set_viewport_size({"width":width,"height":height})
            pane=self.page.locator("#reviewScroll")
            self.assertTrue(pane.evaluate("e=>e.scrollWidth<=e.clientWidth+1"),width)
            self.assertGreater(pane.bounding_box()["height"],height*.65)
            row=self.page.locator("#reviewList .trade-row").first
            self.assertLessEqual(row.bounding_box()["height"],175)
            icon=row.locator(".source-icon").bounding_box()
            name=row.locator("input.rn").bounding_box()
            self.assertGreaterEqual(name["x"]-icon["x"]-icon["width"],5)
            art=row.locator('[data-loop-item]').first
            self.assertGreaterEqual(art.bounding_box()["height"],24)
            self.assertEqual(row.locator('.review-stat').count(),2)
            button=self.page.get_by_role("button",name="Next",exact=True)
            self.assertLessEqual(button.bounding_box()["y"]+button.bounding_box()["height"],height)

    def test_send_uses_free_space_and_separates_controls_without_redundant_copy(self):
        self.page.set_viewport_size({"width":1253,"height":803})
        self.long_inventory()
        self.page.evaluate("async()=>{show(4);await pollSend();}")
        self.assertFalse(self.page.locator("#sendStrip").is_visible())
        self.page.locator("#vtInventory").click()
        self.assertGreater(self.page.locator("#sendStrip").bounding_box()["height"],400)
        self.page.locator("#vtCards").click()
        self.assertEqual(self.page.locator("#v4").get_by_role("link",name="Data from RoUtility").count(),0)
        self.assertNotIn("Queued trades",self.page.locator("#v4").inner_text())
        self.assertFalse(self.page.locator("#jobPhase").is_visible())
        export=self.page.get_by_role("button",name="Export drops/excluded").bounding_box()
        start=self.page.locator("#startBtn").bounding_box()
        self.assertLess(export["y"],start["y"])
        history=self.page.locator("label").filter(has=self.page.locator("#capFromFile")).bounding_box()
        richest=self.page.locator(".recipient-control").bounding_box()
        self.assertGreaterEqual(history["x"]-richest["x"]-richest["width"],20)
        self.assertEqual(self.page.locator("#clearQueueMenu").count(),0)
        self.page.get_by_role("button",name="Settings",exact=True).click()
        self.page.locator("#settingsOverlay").wait_for(state="visible")
        self.assertEqual(self.page.locator("#settingsOverlay").get_by_role(
            "link",name="Data from RoUtility").count(),0)

    def test_small_window_keeps_active_progress_and_log_footer_reachable(self):
        self.page.set_viewport_size({"width":375,"height":600})
        self.long_inventory()
        jobs={"phase":"sending","summary":"Sending trades","sent":1,"cells":[{
            "user_id":n,"username":"Synthetic "+str(n),"state":"active","oldest_days":5,
            "trades":[{"status":"queued","name":"Synthetic trade","desc":"Synthetic items"}]}
            for n in range(10)]}
        self.page.route("**/api/send/jobs",lambda r:r.fulfill(json=jobs))
        self.page.route("**/api/log?*",lambda r:r.fulfill(json={"lines":["Synthetic log"],"start":0}))
        self.page.evaluate("async()=>{show(4);await renderJobs();}")
        self.assertGreaterEqual(self.page.locator("#cardsView").bounding_box()["height"],72)
        self.page.evaluate("async()=>{setSendView('log');await pollSend();}")
        restart=self.page.get_by_role("button", name="Back", exact=True)
        if restart.bounding_box()["y"]+restart.bounding_box()["height"]>600:
            self.assertIn(self.page.evaluate("getComputedStyle(document.documentElement).overflowY"),
                          ("auto","scroll"))
            self.page.mouse.wheel(0,2000)
            self.page.evaluate("async()=>await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        self.assertLessEqual(restart.bounding_box()["y"]+restart.bounding_box()["height"],600)

    def test_active_setup_progress_is_not_removed_with_idle_filler(self):
        self.page.route("**/api/send/jobs",lambda r:r.fulfill(json={
            "phase":"setup","summary":"Waiting for provider cooldown","cells":[]}))
        self.page.evaluate("async()=>{show(4);await renderJobs();}")
        self.assertTrue(self.page.locator("#jobPhase").is_visible())
        self.assertIn("Waiting for provider cooldown",self.page.locator("#jobPhase").inner_text())

    def test_batched_viewports_themes_and_keyboard_actions(self):
        self.generate_mixed()
        self.long_inventory()
        for width,height in ((1282,823),(1198,693),(1253,803),(375,812)):
            for theme in ("dark","light"):
                self.page.set_viewport_size({"width":width,"height":height})
                self.page.evaluate("t=>document.documentElement.dataset.theme=t",theme)
                for step in (1,3,4):
                    self.page.evaluate("n=>show(n)",step)
                    self.assertTrue(self.page.evaluate(
                        "document.documentElement.scrollWidth<=innerWidth"),(width,step))
                    if os.getenv("LAYOUT_SCREENSHOTS"):
                        dest=Path(os.environ["LAYOUT_SCREENSHOTS"])
                        dest.mkdir(exist_ok=True)
                        self.page.screenshot(path=str(dest/f"{width}-{height}-{theme}-step{step}.png"))
        self.page.evaluate("show(3)")
        name=self.page.locator("#reviewList input.rn").first
        name.focus()
        name.fill("Keyboard edited")
        self.assertEqual(self.page.evaluate("state.results[0].group_name"),"Keyboard edited")
        self.page.locator("#reviewSearch").fill("Keyboard edited")
        self.assertEqual(self.page.locator("#reviewList .trade-row:visible").count(),1)
