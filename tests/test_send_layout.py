"""Send navigation, staged editing, phone controls, and Review ordering."""
from copy import deepcopy
import re
import unittest
from playwright.sync_api import expect
from tests import test_pricing_progress_ui as fixture
from tests.test_queue_cards import SAMPLES


class SendLayoutTests(unittest.TestCase):
    setUpClass=fixture.PricingProgressUiTests.__dict__['setUpClass']
    tearDownClass=fixture.PricingProgressUiTests.__dict__['tearDownClass']
    setUp=fixture.PricingProgressUiTests.setUp
    tearDown=fixture.PricingProgressUiTests.tearDown
    compare=fixture.PricingProgressUiTests.compare
    recipe_response=fixture.PricingProgressUiTests.recipe_response
    progress=fixture.PricingProgressUiTests.progress
    show_progress=fixture.PricingProgressUiTests.show_progress

    def test_eight_item_previews_fit_collapsed_and_expanded_at_all_widths(self):
        entry={'path':'custom','payload':{'offer':{'101':4},'require':{'202':4},'offer_robux':100,'require_robux':25}}
        self.recipes={'Match 1':deepcopy(entry),'Match 2':deepcopy(entry)}
        data=self.progress(count=6,offers=2,active=1)
        for cell in data['cells']:
            for trade in cell['trades']:trade['detail']=''
        self.show_progress(data)
        for width in (320,390,760,960,1280,1440,1900):
            self.page.set_viewport_size({'width':width,'height':900})
            for expanded in (False,True):
                toggle=self.page.locator('[data-expand]').first
                if (toggle.get_attribute('aria-expanded')=='true')!=expanded:toggle.click()
                fits=self.page.locator('.progress-offer').evaluate_all("""cards=>cards.every(card=>{
                  const b=card.getBoundingClientRect(),items=[...card.querySelectorAll('[data-loop-item]')],tops=items.map(item=>item.getBoundingClientRect().top);
                  return card.scrollWidth<=card.clientWidth&&items.every(item=>{const r=item.getBoundingClientRect();return r.left>=b.left&&r.right<=b.right;})&&Math.max(...tops)-Math.min(...tops)<1;
                })""")
                self.assertTrue(fits,(width,expanded))
            if width>=1280:
                self.assertEqual(self.page.locator('#cellsGrid').evaluate("el=>getComputedStyle(el).gridTemplateColumns.split(' ').length"),3)

    def test_reduced_motion_resizes_preview_in_the_same_layout_pass(self):
        self.recipes={'Match 1':{'path':'custom','payload':{'offer':{'101':4},'require':{'202':4},
                                                          'offer_robux':100,'require_robux':25}}}
        self.show_progress(self.progress(count=1,offers=1,active=0))
        # Read both sizes within one frame so even a sub-millisecond transition is observable.
        geometry=self.page.locator('.progress-offer').evaluate("""card=>{
          const desktop=card.getBoundingClientRect().width;
          card.style.width='274px';
          const box=card.getBoundingClientRect();
          const tiles=[...card.querySelectorAll('[data-loop-item]')].map(el=>el.getBoundingClientRect());
          return {count:tiles.length,shrunk:box.width<desktop,overflow:card.scrollWidth-card.clientWidth,
            fits:tiles.every((r,i)=>r.left>=box.left && r.right<=box.right && r.width>=24 && Math.abs(r.width-r.height)<1 &&
              Math.abs(r.top-tiles[0].top)<1 && (!i || tiles[i-1].right<=r.left))};
        }""")
        self.assertEqual(geometry,{'count':8,'shrunk':True,'overflow':0,'fits':True})

    def test_send_view_keyboard_shortcuts_change_focus_and_pane_together(self):
        self.page.evaluate('show(4)')
        self.page.locator('#vtCards').focus()
        for key, button, pane in [('ArrowRight', 'vtUsers', 'recipientsPane'),
                                  ('ArrowLeft', 'vtCards', 'cardsView'),
                                  ('End', 'vtInventory', 'inventoryPane'),
                                  ('Home', 'vtCards', 'cardsView')]:
            self.page.keyboard.press(key)
            expect(self.page.locator('#' + button)).to_be_focused()
            expect(self.page.locator('#' + pane)).to_be_visible()

    def test_send_has_three_views_and_inventory_is_separate(self):
        self.page.evaluate('show(4)')
        expect(self.page.locator('.send-toolbar button')).to_have_text(['Sending','Users','Inventory'])
        expect(self.page.locator('#cardsView')).to_be_visible()
        self.page.get_by_role('button',name='Users',exact=True).click()
        expect(self.page.locator('#recipientsPane')).to_be_visible()
        expect(self.page.locator('#queuePane,#vtQueue')).to_have_count(0)
        expect(self.page.locator('#sendStrip')).to_be_hidden()
        self.page.locator('#vtInventory').click()
        expect(self.page.locator('#sendStrip')).to_be_visible()
        self.page.get_by_role('button',name='Sending',exact=True).click()
        expect(self.page.locator('#recipientsPane')).to_be_hidden()
        self.page.get_by_role('button',name='Users',exact=True).click()
        expect(self.page.locator('#sendStrip')).to_be_hidden()

    def test_phone_chrome_settings_and_content_fit(self):
        data=self.progress(count=10,offers=8,active=3)
        for cell in data['cells']:
            for trade in cell['trades']:trade['detail']=''
        self.show_progress(data)
        for width in (320,375,390,640):
            self.page.set_viewport_size({'width':width,'height':844})
            self.page.evaluate('sendRunning=true;updateSendControls()')
            expect(self.page.locator('.winbtns')).to_be_hidden()
            expect(self.page.locator('.header-actions')).to_be_hidden()
            expect(self.page.locator('#appMenu')).to_be_visible()
            expect(self.page.locator('#stopBtn')).to_be_visible()
            expect(self.page.locator('#startBtn')).to_be_hidden()
            geometry=self.page.evaluate("({overflow:document.documentElement.scrollWidth>innerWidth,top:$('cardsView').getBoundingClientRect().top,height:$('cardsView').clientHeight,bottom:$('stopBtn').getBoundingClientRect().bottom})")
            self.assertFalse(geometry['overflow'],geometry);self.assertLess(geometry['top'],240,geometry)
            self.assertGreater(geometry['height'],480,geometry);self.assertLessEqual(geometry['bottom'],844,geometry)
        self.page.locator('#sendOptions summary').click()
        expect(self.page.locator('#capInput')).to_be_visible()
        self.page.locator('#capInput').fill('20')
        self.page.keyboard.press('Escape');expect(self.page.locator('#capInput')).to_be_hidden()
        self.page.locator('#appMenu summary').click();expect(self.page.get_by_role('button',name='Save setup',exact=True)).to_be_visible()
        self.page.keyboard.press('Escape')
        self.assertFalse(self.errors,self.errors)

    def test_desktop_window_controls_require_native_bridge(self):
        expect(self.page.locator('.winbtns')).to_be_hidden()
        self.page.evaluate("window.pywebview={api:{}};window.dispatchEvent(new Event('pywebviewready'))")
        expect(self.page.locator('.winbtns')).to_be_visible()
        self.page.set_viewport_size({'width':390,'height':844})
        expect(self.page.locator('.winbtns')).to_be_hidden()

    def test_run_settings_popover_fits_beside_desktop_tabs_and_closes(self):
        self.page.evaluate('show(4)')
        for width in (960,1280,1600):
            self.page.set_viewport_size({'width':width,'height':900})
            expect(self.page.locator('#sendOptions summary')).to_be_visible()
            expect(self.page.locator('#capInput')).to_be_hidden()
            self.page.locator('#sendOptions summary').click()
            expect(self.page.locator('#capInput')).to_be_visible()
            expect(self.page.locator('#recipientTopCount')).to_be_visible()
            position=self.page.locator('#sendOptions .send-options-content').bounding_box()
            self.assertGreaterEqual(position['x'],0)
            self.assertLessEqual(position['x']+position['width'],width)
            tabs=self.page.locator('.send-toolbar').bounding_box()
            summary=self.page.locator('#sendOptions summary').bounding_box()
            self.assertLessEqual(tabs['x']+tabs['width'],summary['x'])
            self.assertLess(abs(tabs['y']+tabs['height']/2-summary['y']-summary['height']/2),1)
            self.page.keyboard.press('Escape')
            expect(self.page.locator('#capInput')).to_be_hidden()
            expect(self.page.locator('#sendOptions summary')).to_be_focused()
            self.page.locator('#sendOptions summary').click()
            self.page.locator('.send-heading').click()
            expect(self.page.locator('#capInput')).to_be_hidden()
            self.assertTrue(self.page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
        self.page.set_viewport_size({'width':390,'height':844})
        expect(self.page.locator('#sendOptions summary')).to_be_visible()
        expect(self.page.locator('#capInput')).to_be_hidden()
        self.page.locator('#sendOptions summary').click();expect(self.page.locator('#capInput')).to_be_visible()
        self.page.set_viewport_size({'width':1280,'height':900})
        expect(self.page.locator('#capInput')).to_be_hidden()

    def test_pc_inventory_uses_original_sizing_and_phone_grid_stays_compact(self):
        self.page.evaluate("show(4);setSendView('inventory',false)")
        self.page.wait_for_load_state('networkidle')
        self.page.evaluate("state.gate=Array.from({length:24},(_,i)=>({...state.inv[i%state.inv.length],ccid:'layout-'+i}));renderGrid('sendStrip')")
        expect(self.page.locator('#sendStrip .cimg .badge-overlay [data-badge]').first).to_be_visible()
        expect(self.page.locator('#sendStrip .cbody [data-badge]')).to_have_count(0)
        for width,columns,gap in ((1280,6,'12px'),(390,3,'5px'),(520,4,'5px')):
            self.page.set_viewport_size({'width':width,'height':900})
            self.page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
            geometry=self.page.locator('#sendStrip').evaluate("el=>({columns:getComputedStyle(el).gridTemplateColumns.split(' ').length,gap:getComputedStyle(el).gap,art:el.querySelector('.cimg').getBoundingClientRect().height})")
            self.assertEqual(geometry['columns'],columns,geometry)
            self.assertEqual(geometry['gap'],gap,geometry)
            if width==1280:self.assertGreaterEqual(geometry['art'],168)
            else:self.assertEqual(geometry['art'],36)

    def test_image_slots_stay_the_same_size_for_one_and_two_trades(self):
        for width in (320,390,1280):
            self.page.set_viewport_size({'width':width,'height':900})
            reference=None
            for count in (1,2):
                data=self.progress(count=1,offers=count,active=0)
                for trade in data['cells'][0]['trades']:trade.update(status='queued',detail='')
                data['cells'][0]['trades'][0]['status']='sending'
                self.show_progress(data)
                expect(self.page.locator('.progress-offer')).to_have_count(1)
                expect(self.page.locator('.progress-offer [data-loop-item]').first).to_be_visible()
                self.page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
                sizes=self.page.locator('.progress-offer [data-loop-item]').evaluate_all('els=>els.map(el=>el.getBoundingClientRect().width)')
                if reference is None:reference=sizes[0]
                self.assertTrue(all(abs(size-reference)<1 and 24<=size<=52 for size in sizes),
                                (width,count,reference,sizes))
                self.assertTrue(self.page.locator('.progress-offer').evaluate_all("els=>els.every(el=>getComputedStyle(el).borderTopWidth==='0px'&&getComputedStyle(el).backgroundColor==='rgba(0, 0, 0, 0)')"))
                if width==1280 and count==2:
                    self.page.locator('[data-expand]').click()
                    expect(self.page.locator('.progress-offer')).to_have_count(2)
                    boxes=self.page.locator('.progress-offer').evaluate_all('els=>els.map(el=>{const b=el.getBoundingClientRect();return {x:b.x,y:b.y,right:b.right}})')
                    self.assertLess(abs(boxes[0]['y']-boxes[1]['y']),1,boxes)
                    self.assertGreaterEqual(boxes[1]['x'],boxes[0]['right'])
            if width==1280:
                self.page.locator('[data-expand]').click()
                self.assertLess(self.page.locator('.progress-recipient').bounding_box()['width'],self.page.locator('#cardsView').bounding_box()['width']*.6)

    def test_status_strip_shows_counts_and_today_without_errors(self):
        status={'running':True,'trades_sent':7,'trades_24h':12,'cap_24h':100,
                'last_error':'<img src=x onerror=alert(1)>'}
        # Own the status endpoint too: any initial poll must agree with the
        # state under test, even if its response finishes after networkidle.
        self.page.route('**/api/send/status',lambda route:route.fulfill(json=status))
        self.page.evaluate("show(4);clearInterval(state.pollTimer);state.pollTimer=null")
        self.page.wait_for_load_state('networkidle')
        self.page.evaluate("s=>{sendPrepared=false;sendPreparing=false;renderSendSummary(s)}",status)
        expect(self.page.locator('.send-run-state')).to_have_text('Running')
        expect(self.page.locator('.send-run-stat').first.locator('b')).to_have_text('7')
        expect(self.page.get_by_role('progressbar',name='Trades sent in the last 24 hours')).to_have_attribute('aria-valuenow','12')
        label_tops=self.page.locator('.send-run-stat>span:first-child').evaluate_all('els=>els.map(el=>el.getBoundingClientRect().top)')
        self.assertLess(max(label_tops)-min(label_tops),1,label_tops)
        expect(self.page.locator('.send-daily-stat')).to_contain_text('Today')
        expect(self.page.locator('.send-run-error')).to_have_count(0)
        expect(self.page.locator('#sendRunStatus')).not_to_contain_text('<img')
        status.clear()
        status.update(phase='done',summary='Error: private failure details',last_error='private failure details')
        self.page.evaluate("s=>renderSendSummary(s)",status)
        expect(self.page.locator('#sendRunStatus')).not_to_contain_text('private failure details')
        expect(self.page.locator('#sendRunStatus img')).to_have_count(0)
        expect(self.page.locator('#vtInventory')).to_have_text('Inventory')
        self.assertFalse(self.errors,self.errors)

    def test_status_summary_and_wait_reason_remain_visible_in_every_send_view(self):
        self.page.evaluate('show(4)');self.page.wait_for_load_state('networkidle')
        self.page.evaluate("clearInterval(state.pollTimer);state.pollTimer=null")
        for width in (320,960,1440):
            self.page.set_viewport_size({'width':width,'height':900})
            for view in ('cards','users','inventory'):
                self.page.evaluate("""view=>{
                  setSendView(view,false);sendPrepared=false;sendPreparing=false;
                  renderSendSummary({running:true,phase:'waiting',trades_sent:7,trades_24h:12,cap_24h:100,summary:'24h trade cap — 20 min remaining'});
                }""",view)
                expect(self.page.locator('.send-run-state b')).to_have_text('24h cap wait')
                expect(self.page.locator('.send-run-state [data-status-time]')).to_have_text('20 min')
                expect(self.page.locator('.send-run-detail')).to_have_count(0)
                expect(self.page.locator('.send-daily-stat')).to_contain_text('Today')
                self.assertFalse(self.page.locator('#sendRunStatus').evaluate('el=>el.scrollWidth>el.clientWidth'))

    def test_real_worker_wait_messages_become_one_activity_with_a_countdown(self):
        self.page.evaluate('show(4)');self.page.wait_for_load_state('networkidle')
        self.page.evaluate('clearInterval(state.pollTimer);state.pollTimer=null')
        for reason,label in (('Waiting before sending trades','Startup wait'),('Waiting for holds to clear','Hold wait'),('Waiting for 24h trade cap window','24h cap wait')):
            for width in (320,375,760,1440):
                self.page.set_viewport_size({'width':width,'height':844})
                self.page.evaluate("reason=>{sendPrepared=false;sendPreparing=false;renderSendSummary({running:true,phase:'waiting',summary:reason+' - 2m 30s remaining',trades_sent:7,trades_24h:12,cap_24h:100})}",reason)
                expect(self.page.locator('.send-run-activity b')).to_have_text(label)
                expect(self.page.locator('[data-status-time]')).to_have_text('2m 30s')
                self.assertFalse(self.page.locator('#sendRunStatus').evaluate('el=>el.scrollWidth>el.clientWidth'))
                boxes=self.page.locator('#sendRunStatus>.send-run-state,#sendRunStatus>.send-run-stat').evaluate_all('els=>els.map(el=>{const b=el.getBoundingClientRect();return {left:b.left,right:b.right,top:b.top,bottom:b.bottom};})')
                self.assertTrue(all(boxes[i]['right']<=boxes[i+1]['left'] for i in range(2)),(width,boxes))
        self.page.evaluate("renderSendSummary({running:true,phase:'waiting',summary:'Unrecognized wait <img src=x onerror=alert(1)>'})")
        expect(self.page.locator('.send-run-activity b')).to_have_text('Unrecognized wait <img src=x onerror=alert(1)>')
        expect(self.page.locator('#sendRunStatus img')).to_have_count(0)

    def test_terminal_status_distinguishes_a_stopped_run_from_completion(self):
        self.page.evaluate('show(4)');self.page.wait_for_load_state('networkidle')
        self.page.evaluate('clearInterval(state.pollTimer);state.pollTimer=null;sendPrepared=false;sendPreparing=false')
        for summary,label in (('Stopped','Stopped'),('Stopped by user','Stopped'),('Cancelled at startup warning','Stopped'),('Done · sent 7','Finished')):
            self.page.evaluate("summary=>renderSendSummary({running:false,phase:'done',summary,trades_sent:7})",summary)
            expect(self.page.locator('.send-run-activity b')).to_have_text(label)

    def test_header_drops_repeated_details_but_keeps_counts_and_automatic_stop_reasons(self):
        self.page.evaluate('show(4)');self.page.wait_for_load_state('networkidle')
        self.page.evaluate('clearInterval(state.pollTimer);state.pollTimer=null')
        cases=[
            ({'running':True,'preparing':True,'phase':'setup','summary':'Preparing run…'},'Preparing'),
            ({'running':True,'preparing':True,'phase':'searching','summary':'Gathering owners 7/18 items (Silver Crown)'},'Preparing'),
            ({'running':True,'phase':'prepared','summary':'Starting prepared run…'},'Starting'),
            ({'running':False,'phase':'done','summary':'Done · sent 42'},'Finished'),
            ({'running':False,'phase':'done','summary':'Stopped by user'},'Stopped'),
        ]
        for status,label in cases:
            for width in (320,960):
                self.page.set_viewport_size({'width':width,'height':844})
                self.page.evaluate("s=>{sendPrepared=false;sendPreparing=!!s.preparing;renderSendSummary({...s,trades_sent:42,trades_24h:47,cap_24h:100})}",status)
                expect(self.page.locator('.send-run-activity b')).to_have_text(label)
                expect(self.page.locator('.send-run-context')).to_have_count(0)
                expect(self.page.locator('.send-run-stat').first.locator('b')).to_have_text('42')
                self.assertFalse(self.page.locator('#sendRunStatus').evaluate('el=>el.scrollWidth>el.clientWidth'))
        self.page.evaluate("sendPreparing=false;renderSendSummary({running:false,phase:'done',summary:'Stopped: Roblox trade limit reached'})")
        expect(self.page.locator('.send-run-activity b')).to_have_text('Stopped')
        expect(self.page.locator('.send-run-context')).to_have_text('Roblox trade limit reached')

    def test_review_reorder_keeps_provider_contributions_together(self):
        rows=deepcopy(SAMPLES)
        self.page.evaluate('rows=>{state.pricing.resultContributions=rows;state.results=PricingState.visible(rows);show(3)}',rows)
        self.page.get_by_role('button',name='Actions for Review trade 1',exact=True).click()
        self.page.get_by_role('menuitem',name='Move down',exact=False).click()
        self.assertEqual(self.page.evaluate('state.pricing.resultContributions.map(t=>t.contributionId)'),['down','up-r','up-u','custom','four','usd'])
        card=self.page.locator('.review-cell').nth(1);card.focus();card.press('Alt+ArrowUp')
        self.assertEqual(self.page.evaluate('state.pricing.resultContributions.map(t=>t.contributionId)'),[t['contributionId'] for t in rows])
        self.assertFalse(self.errors,self.errors)

    def test_review_drag_waits_for_threshold_and_commits_on_release(self):
        rows=deepcopy(SAMPLES)
        self.page.evaluate('rows=>{state.pricing.resultContributions=rows;state.results=PricingState.visible(rows);show(3)}',rows)
        original=self.page.evaluate('JSON.stringify(state.pricing.resultContributions)')
        grip=self.page.locator('.review-cell .loop-grip').first.bounding_box()
        x,y=grip['x']+grip['width']/2,grip['y']+grip['height']/2
        self.page.mouse.move(x,y);self.page.mouse.down();self.page.mouse.move(x+3,y+1);self.page.mouse.up()
        self.assertEqual(self.page.evaluate('JSON.stringify(state.pricing.resultContributions)'),original)
        self.page.mouse.move(x,y);self.page.mouse.down();self.page.mouse.move(x+7,y)
        expect(self.page.locator('.loop-drag-ghost')).to_have_count(1)
        box=self.page.locator('.review-cell').nth(2).bounding_box()
        self.page.mouse.move(box['x']+box['width']-4,box['y']+box['height']/2,steps=5)
        self.assertEqual(self.page.evaluate('JSON.stringify(state.pricing.resultContributions)'),original)
        self.page.mouse.up()
        self.assertEqual(self.page.evaluate('state.pricing.resultContributions.map(t=>t.contributionId)'),['down','custom','up-r','up-u','four','usd'])

    def test_review_clears_on_staging_and_edit_restores_batch_after_cancelling_preparation(self):
        store=[];revision=0;cancelled=[]
        def queue(route):
            nonlocal store,revision
            if route.request.method=='POST':store=route.request.post_data_json['contributions'];revision+=1
            route.fulfill(json={'queue':store,'contributions':store,'revision':revision})
        self.page.route('**/api/queue',queue)
        self.page.route('**/api/send/cancel-preparation',lambda route:(cancelled.append(True),route.fulfill(json={'ok':True})))
        self.page.evaluate('rows=>{state.pricing.resultContributions=rows;state.results=PricingState.visible(rows);show(3)}',deepcopy([SAMPLES[0],SAMPLES[2]]))
        self.page.evaluate('queueAll()')
        expect(self.page.locator('#v4')).to_be_visible()
        self.page.wait_for_load_state('networkidle')
        self.assertEqual(self.page.evaluate('state.results.length'),0);self.assertEqual(len(store),2)
        self.page.route('**/api/send/status',lambda route:route.fulfill(json={'running':True,'awaiting_review':True,'trades_sent':0}))
        self.page.evaluate('sendRunning=true;sendPrepared=true;updateSendControls()')
        self.page.get_by_role('button',name='Edit trades',exact=True).click()
        expect(self.page.locator('#v3')).to_be_visible()
        self.assertEqual(self.page.evaluate('state.results.length'),2);self.assertEqual(store,[]);self.assertEqual(cancelled,[True])
        self.assertFalse(self.errors,self.errors)
