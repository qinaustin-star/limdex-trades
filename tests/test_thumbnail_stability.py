"""Real browser checks for decoded thumbnail retention during UI updates."""
import unittest
from tests import test_compact_review as review


class ThumbnailStabilityTests(unittest.TestCase):
    setUpClass = classmethod(review.CompactReviewTests.setUpClass.__func__)
    tearDownClass = classmethod(review.CompactReviewTests.tearDownClass.__func__)
    setUp = review.CompactReviewTests.setUp
    tearDown = review.CompactReviewTests.tearDown
    def remember(self, selector):
        self.page.wait_for_function("s=>[...document.querySelectorAll(s)].length>0 && [...document.querySelectorAll(s)].every(i=>i.complete&&i.naturalWidth>0)",arg=selector)
        self.page.evaluate("s=>{window.imagesBefore=[...document.querySelectorAll(s)];window.imageLoads=0;imagesBefore.forEach(i=>i.addEventListener('load',()=>imageLoads++));}",selector)

    def unchanged(self, selector):
        self.page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        self.assertTrue(self.page.evaluate("s=>{const now=[...document.querySelectorAll(s)];return now.length===imagesBefore.length&&now.every((img,n)=>img===imagesBefore[n]&&img.isConnected&&img.complete&&img.naturalWidth>0&&getComputedStyle(img).display!=='none')&&imageLoads===0;}",selector))

    def test_combo_sources_totals_and_display_source_keep_inventory_images(self):
        selector='#downCards .cimg>img'
        self.remember(selector)
        self.page.evaluate("toggleSel('101',document.querySelector('#downCards [data-asset=\"101\"]'))")
        for _ in range(6):
            self.page.locator('#t2').fill('2400')
            self.page.locator('#comboBasis').click()
            self.unchanged(selector)
        self.page.evaluate("rotateDisplayBasis()")
        self.unchanged(selector)
        self.page.evaluate("showSkeletons($('downCards'),6);renderCards()")
        self.unchanged(selector)

    def test_custom_slots_catalog_and_send_inventory_keep_images(self):
        self.page.evaluate("async()=>{await loadGate();renderGrid('sendStrip');show(4);setSendView('inventory');}")
        self.remember('#sendStrip .cimg>img')
        self.page.evaluate("renderGrid('sendStrip');renderGrid('sendStrip')")
        self.unchanged('#sendStrip .cimg>img')
        self.page.evaluate("async()=>{addCustomTrade();customOffer=['101'];customReq=['202'];renderCustomTrade();await customSearch();}")
        self.remember('#cOfferSlots .slot-art>img,#cReqSlots .slot-art>img')
        self.page.locator('#cRobux').fill('10')
        self.page.evaluate('renderCustomTrade();renderCustomTrade()')
        self.unchanged('#cOfferSlots .slot-art>img,#cReqSlots .slot-art>img')
        self.remember('#cSearchGrid .invimg>img')
        self.page.evaluate('customSearch()')
        self.unchanged('#cSearchGrid .invimg>img')

    def test_reordering_cards_retains_images_by_item_identity(self):
        self.remember('#downCards .cimg>img')
        self.page.evaluate("()=>{window.byAsset=new Map([...document.querySelectorAll('#downCards [data-asset]')].map(c=>[c.dataset.asset,c.querySelector('.cimg>img')]));state.inv.reverse();renderCards();}")
        self.assertTrue(self.page.evaluate("()=>[...document.querySelectorAll('#downCards [data-asset]')].every(c=>c.querySelector('.cimg>img')===byAsset.get(c.dataset.asset))&&imageLoads===0"))

    def test_display_switch_retains_keyboard_focus_after_save_and_failure(self):
        page = self.page
        button = page.locator('#displayBasis')
        page.evaluate("""() => {
            const fetch = window.fetch.bind(window);
            window.writes = 0;
            window.fetch = async (url, init) => {
                if (url === "/api/config" && init?.method === "POST") {
                    if (++window.writes === 1) await new Promise(resolve => window.finishSave = resolve);
                    else return new Response("", {status: 500});
                }
                return fetch(url, init);
            };
        }""")
        button.focus()
        page.keyboard.press("Enter")
        self.assertEqual(button.get_attribute("aria-busy"), "true")
        page.keyboard.press("Enter")
        self.assertEqual(page.evaluate("window.writes"), 1)
        page.evaluate("window.finishSave()")
        page.wait_for_function("!document.querySelector('#displayBasis').hasAttribute('aria-busy')")
        self.assertTrue(button.evaluate("el=>el===document.activeElement"))
        page.keyboard.press("Enter")
        page.wait_for_function("!document.querySelector('#displayBasis').hasAttribute('aria-busy')")
        self.assertEqual(page.evaluate("window.writes"), 2)
        self.assertTrue(button.evaluate("el=>el===document.activeElement"))
        self.assertTrue(button.is_enabled())

    def test_downgrade_switch_updates_value_in_place(self):
        with self.client.get('/api/gate') as response:
            inventory=response.get_json()
        for item in inventory['instances']:
            if str(item['asset_id'])=='101':
                item.update(value=100,demand=1)
        with self.client.get('/api/pricing/catalog') as response:
            catalog=response.get_json()
        catalog['items']['101'].update(value=200,demand='Amazing')
        # Own the provider responses as well as the initial state, so a real
        # inventory/pricing refresh cannot replace this test's 100/200 prices.
        self.page.route('**/api/gate?user_id=*',lambda route:route.fulfill(json=inventory))
        self.page.route('**/api/pricing/catalog',lambda route:route.fulfill(json=catalog))
        self.page.evaluate("""async()=>{
          await loadInventory({force:true});
          state.displayValueBasis='rolimons_value';
          updateBasisIcons();
          renderCards();
        }""")
        self.remember('#downCards .cimg>img')
        self.assertEqual(self.page.locator('#downCards [data-display-price="101"]').text_content(), '100')
        self.assertEqual(self.page.locator('header #displayBasis').count(), 0)
        self.page.locator('#v1 #displayBasis').click()
        self.page.wait_for_function("state.displayValueBasis==='routility_value'")
        self.assertEqual(self.page.locator('#downCards [data-display-price="101"]').text_content(), '200')
        self.assertEqual(self.page.locator('#downCards [data-display-demand]').count(), 0)
        self.assertIn('RoUtility Value', self.page.locator('#v1 #displayBasis').inner_text())
        self.assertEqual(self.page.locator('#downCards [data-display-provider]').first.get_attribute('src'),
                         '/static/routility.png')
        self.unchanged('#downCards .cimg>img')
        self.page.evaluate('async()=>{await loadInventory({force:true});renderCards();}')
        self.assertEqual(self.page.locator('#downCards [data-display-price="101"]').text_content(), '200')
        self.unchanged('#downCards .cimg>img')

    def test_user_previews_and_progress_updates_keep_their_images(self):
        url='/static/item-badges/rare.png'
        preview={'preview':[{'user_id':8,'username':'Fixture','rank':1,'oldest_days':4,'avatar':url,
            'trades':[{'type':'Fixture','offer':[{'id':'101','name':'Offer','qty':1,'value':100,'image':url}],
                      'required':[{'id':'202','name':'Request','qty':1,'value':120,'image':url}]}]}]}
        status={'running':True,'awaiting_review':True,'users_preview_ready':True,
                'started_at':987,'phase':'prepared','trades_sent':0}
        job={'phase':'sending','run_id':987,'cells':[{'user_id':'8','username':'Fixture','oldest_days':4,
             'state':'active','trades':[{'status':'sending','name':'Fixture','desc':'Fixture'}]}],
             'avatars':{'8':url}}
        # Register every response before show(4) starts its initial status poll.
        # A shared-fixture response must not overwrite a one-off rendered avatar.
        self.page.route('**/api/send/status',lambda route:route.fulfill(json=status))
        self.page.route('**/api/users/preview',lambda route:route.fulfill(json=preview))
        self.page.route('**/api/send/jobs',lambda route:route.fulfill(json=job))
        self.page.route('**/api/send/recipes',lambda route:route.fulfill(json={'run_id':987,'recipes':{
            'Fixture':{'path':'custom','payload':{'offer':{'101':1},'require':{'202':1}}}}}))
        self.page.evaluate("""async()=>{
          show(4);clearInterval(state.pollTimer);state.pollTimer=null;
          setSendView('users',false);await pollSend();
        }""")
        self.page.wait_for_load_state('networkidle')
        self.assertEqual(self.page.locator('#usersView .progress-avatar img').count(),1)
        self.remember('#usersView img')
        preview['preview'][0]['oldest_days']=5
        self.page.evaluate('async()=>await loadUsersPreview(true)')
        self.assertEqual(self.page.locator('#usersView .progress-person-name>span').inner_text(),
                         'Oldest item 5.0 days')
        self.unchanged('#usersView img')
        status.update(awaiting_review=False,phase='sending')
        self.page.evaluate("async()=>{setSendView('cards',false);await pollSend();}")
        self.page.locator('#cellsGrid .queue-items img').first.wait_for(state='attached')
        self.assertEqual(self.page.locator('#cellsGrid .progress-avatar img').count(),1)
        self.assertEqual(self.page.locator('#cellsGrid .queue-items>[data-loop-item]>img').count(),2)
        self.remember('#cellsGrid .progress-avatar img,#cellsGrid .queue-items img')
        job['cells'][0]['trades'][0]['status']='sent'
        self.page.evaluate('async()=>await pollSend()')
        self.assertEqual(self.page.locator('#cellsGrid .badge-st.st-sent').count(),1)
        self.unchanged('#cellsGrid .progress-avatar img,#cellsGrid .queue-items img')
