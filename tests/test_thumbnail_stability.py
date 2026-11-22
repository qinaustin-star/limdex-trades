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
        self.page.evaluate("async()=>{await loadGate();renderGrid('sendStrip');show(4);$('vtInventory').click();}")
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

    def test_user_previews_and_progress_updates_keep_their_images(self):
        self.page.evaluate("""()=>{
          const url='/static/item-badges/rare.png';
          window.preview={preview:[{user_id:8,username:'Fixture',rank:1,oldest_days:4,avatar:url,
            trades:[{type:'Fixture',offer:[{id:'101',name:'Offer',qty:1,value:100,image:url}],
              required:[{id:'202',name:'Request',qty:1,value:120,image:url}]}]}]};
          renderUsersPreview(preview);
        }""")
        self.remember('#usersView img')
        self.page.evaluate("preview.preview[0].oldest_days=5;renderUsersPreview(preview)")
        self.unchanged('#usersView img')
        job={'phase':'sending','cells':[{'user_id':8,'username':'Fixture','oldest_days':4,
             'state':'active','trades':[{'status':'sending','name':'Fixture','desc':'Fixture'}]}],
             'avatars':{'8':'/static/item-badges/rare.png'}}
        self.page.route('**/api/send/jobs',lambda route:route.fulfill(json=job))
        self.page.evaluate('renderJobs()')
        self.remember('#cellsGrid .avatar img')
        job['cells'][0]['trades'][0]['status']='sent'
        self.page.evaluate('renderJobs()')
        self.unchanged('#cellsGrid .avatar img')
