"""Preparation can be reviewed and started without a second scan or confirmation popup."""
from copy import deepcopy
import unittest
from playwright.sync_api import expect
from tests import test_compact_review as fixture
from tests.test_queue_cards import SAMPLES


class PrepareUiTests(unittest.TestCase):
    setUpClass=classmethod(fixture.CompactReviewTests.setUpClass.__func__)
    tearDownClass=classmethod(fixture.CompactReviewTests.tearDownClass.__func__)
    tearDown=fixture.CompactReviewTests.tearDown

    def setUp(self):
        fixture.CompactReviewTests.setUp(self)
        self.phase='idle';self.prepares=0;self.starts=0;self.stops=0;self.stale=False
        self.entry=deepcopy(SAMPLES[0])
        self.page.route('**/api/queue',lambda route:route.fulfill(json={'queue':[self.entry],'contributions':[self.entry],'revision':1}))
        def prepare(route):
            self.prepares+=1;self.phase='setup';route.fulfill(json={'ok':True,'groups':1})
        def start(route):
            self.starts+=1
            if self.stale:route.fulfill(status=409,json={'error':'Trades or run settings changed. Prepare again before starting.'});return
            self.phase='sending';route.fulfill(json={'ok':True,'prepared':True})
        def stop(route):
            self.stops+=1;self.phase='idle';route.fulfill(json={'ok':True})
        self.page.route('**/api/send/prepare',prepare);self.page.route('**/api/send/start',start);self.page.route('**/api/send/stop',stop)
        self.page.route('**/api/send/status',lambda route:route.fulfill(json={'running':self.phase!='idle',
            'preparing':self.phase in ('setup','searching'),'awaiting_review':self.phase=='prepared',
            'phase':self.phase,'summary':'Ready for review - no trades sent' if self.phase=='prepared' else '',
            'trades_sent':0,'users_preview_ready':self.phase in ('prepared','sending'),'started_at':123}))
        self.page.route('**/api/send/jobs',lambda route:route.fulfill(json={'phase':self.phase,'cells':[],
            'summary':'Finding candidate owners' if self.phase in ('setup','searching') else ''}))
        def users(route):
            if self.phase in ('prepared','sending'):
                route.fulfill(json={'preview':[{'user_id':222,'username':'MatchedTrader','rank':1,'oldest_days':4.2,
                    'trades':[{'type':'Upgrade Crown','offer':[{'id':101,'name':'Azure Crown','qty':2,'value':1200}],
                               'required':[{'id':202,'name':'Rare Crown','qty':1,'value':2600}],'offering_robux':100,'required_robux':0}]}]})
            else:route.fulfill(status=400,json={'preview':[]})
        self.page.route('**/api/users/preview',users)
        self.page.evaluate('async()=>{show(4);await refreshQueue();await pollSend()}')

    def ready(self):
        self.page.get_by_role('button',name='Prepare',exact=True).click()
        expect(self.page.locator('#prepareBtn')).to_have_text('Preparing\u2026')
        self.phase='prepared';self.page.evaluate('pollSend()')
        expect(self.page.locator('#usersView')).to_be_visible()
        expect(self.page.locator('#usersView')).to_contain_text('MatchedTrader')

    def test_empty_matches_button_prepares_without_sending(self):
        self.page.get_by_role('button',name='Users',exact=True).click()
        button=self.page.get_by_role('button',name='Prepare users',exact=True)
        expect(button).to_be_visible()
        for width in (375,1280):
            self.page.set_viewport_size({'width':width,'height':900})
            positions=self.page.evaluate("""()=>{
              const pane=$('usersView').getBoundingClientRect(),button=$('prepareMatchesBtn').getBoundingClientRect();
              return {pane:pane.x+pane.width/2,button:button.x+button.width/2};
            }""")
            self.assertLess(abs(positions['pane']-positions['button']),1,positions)
        button.click()
        self.page.wait_for_function('sendPreparing&&!sendStarting')
        self.assertEqual(self.prepares,1);self.assertEqual(self.starts,0)
        expect(self.page.locator('#usersView')).to_contain_text('Loading inventory')
        expect(button).to_have_count(0)
        self.phase='prepared';self.page.evaluate('pollSend()')
        expect(self.page.locator('#usersView')).to_contain_text('MatchedTrader')
        self.assertEqual(self.starts,0)

    def test_enter_send_previews_cached_recipients_without_preparing_or_hydrating(self):
        reads, avatars = [], []
        def cached(route):
            reads.append(route.request.post_data_json)
            route.fulfill(json={'partial': True, 'cached': True, 'preview': [
                {'user_id': 45, 'username': 'CachedTrader', 'oldest_days': 12, 'trade_types': ['A']}],
                'trades_by_name': {'A': {'type': 'A', 'required': [{'name': 'Silver Crown'}]}}})
        self.page.route('**/api/users/cached', cached)
        self.page.route('**/api/users/avatars?*', lambda r: (avatars.append(1), r.fulfill(json={})))
        self.page.evaluate('show(4)')
        self.page.locator('#vtUsers').click()
        expect(self.page.locator('.match-progress')).to_have_text('Cached')
        self.page.locator('.match-toolbar input').fill('silver')
        expect(self.page.locator('#usersView')).to_contain_text('CachedTrader')
        expect(self.page.locator('#prepareBtn')).to_be_enabled()
        expect(self.page.locator('#sendBack')).to_be_enabled()
        expect(self.page.locator('#stopBtn')).to_be_disabled()
        self.assertEqual(reads[-1], {'revision': 1})
        self.assertEqual((self.prepares, self.starts, avatars), (0, 0, []))
        self.page.evaluate('state.queue=[];state.queueRevision++;scheduleCachedUsers()')
        expect(self.page.locator('#usersView')).not_to_contain_text('CachedTrader')

    def test_progressive_search_survives_early_start_countdown_and_final_ranking(self):
        approvals = []
        status = dict(running=True, preparing=True, phase='searching', started_at=400,
                      can_start=True, preparation_id='current', partial_count=1, preview_revision=1,
                      users_preview_ready=False, preparation={'stage': 'owners', 'completed': 2, 'total': 5})
        data = {'partial': True, 'preview': [
            {'user_id': 1, 'username': 'TraderOne', 'oldest_days': 8, 'trade_types': ['A']}],
            'trades_by_name': {'A': {'type': 'A', 'required': [{'name': 'Silver Crown'}]}}}
        def approve(route):
            approvals.append(route.request.post_data_json)
            status.update(can_start=False, startup_remaining=85)
            route.fulfill(json={'ok': True, 'prepared': True})
        self.page.route('**/api/send/start', approve)
        self.page.route('**/api/send/status', lambda r: r.fulfill(json=status))
        self.page.route('**/api/users/preview', lambda r: r.fulfill(json=data))
        self.page.evaluate("async()=>{setSendView('users',false);await pollSend()}")
        expect(self.page.locator('.match-progress')).to_have_text('Owners 2/5')
        search = self.page.locator('.match-toolbar input')
        search.fill('crown traderone')
        data['preview'].append({'user_id': 2, 'username': 'TraderTwo', 'oldest_days': 4, 'trade_types': ['A']})
        status.update(partial_count=2, preview_revision=2, summary='38 checked · resumes in 59s',
                      preparation={'stage':'profiles', 'checked':38, 'retry_in':59})
        self.page.evaluate('pollSend()')
        expect(self.page.locator('.match-progress')).to_have_text('38 checked · resumes in 59s')
        expect(search).to_be_focused()
        expect(search).to_have_value('crown traderone')
        expect(self.page.locator('[data-user-count]')).to_have_text('1 / 2')
        expect(self.page.locator('.loop-position')).to_have_text('…')
        for width in (320, 375, 1280):
            self.page.set_viewport_size({'width': width, 'height': 820})
            for button in ('startBtn', 'stopBtn'):
                expect(self.page.locator('#'+button)).to_be_visible()
                expect(self.page.locator('#'+button)).to_be_enabled()
            self.assertTrue(self.page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
        self.page.locator('#startBtn').click()
        self.page.get_by_role('dialog').get_by_role('button', name='Start send', exact=True).click()
        expect(self.page.locator('[data-status-time]')).to_have_text('1m 25s')
        status.update(summary='38 checked · resumes in 58s')
        status['preparation']['retry_in'] = 58
        self.page.evaluate('pollSend()')
        expect(self.page.locator('.match-progress')).to_have_text('38 checked · resumes in 58s')
        expect(search).to_have_value('crown traderone')
        expect(self.page.locator('#startBtn')).to_be_disabled()
        self.assertEqual(approvals, [{'dry_run': False, 'preparation_id': 'current'}])
        data['partial'] = False
        data['preview'].reverse()
        status.update(phase='waiting', preparing=False, users_preview_ready=True, preview_revision=3,
                      summary='Waiting before sending trades - 1m 20s remaining')
        self.page.evaluate('pollSend()')
        expect(search).to_have_value('crown traderone')
        expect(self.page.locator('.match-progress')).to_be_hidden()
        expect(self.page.locator('.loop-position')).to_have_text('#2')
        expect(self.page.locator('[data-status-time]')).to_have_text('1m 20s')
        expect(self.page.locator('#usersView')).to_be_visible()

    def test_preparation_stages_render_real_counts_and_escape_item_names(self):
        self.page.evaluate("""()=>{
          setSendView('users',false);MatchCards.hide();
          PreparationUI.render($('usersView'),{phase:'searching',preparation:{stage:'owners',completed:7,total:18,item_name:'<img src=x onerror=window.prepInjected=true>'}});
        }""")
        expect(self.page.get_by_role('progressbar',name='Gathering owners')).to_have_attribute('aria-valuenow','7')
        expect(self.page.get_by_role('progressbar',name='Gathering owners')).to_have_attribute('aria-valuemax','18')
        expect(self.page.locator('.preparation-item')).to_have_text('<img src=x onerror=window.prepInjected=true>')
        self.assertFalse(self.page.evaluate('Boolean(window.prepInjected)'))
        for width in (320,390,960,1440):
            self.page.set_viewport_size({'width':width,'height':720})
            self.assertTrue(self.page.locator('.preparation-card').evaluate('el=>el.scrollWidth<=el.clientWidth'))
        self.page.evaluate("PreparationUI.render($('usersView'),{phase:'searching',preparation:{stage:'matching',completed:3,total:12}})")
        expect(self.page.locator('.preparation-steps [aria-current=step]')).to_have_text('3Matching')
        expect(self.page.get_by_role('progressbar',name='Matching users')).to_have_attribute('aria-valuenow','3')
        self.page.evaluate("""PreparationUI.render($('usersView'),{phase:'searching',
            summary:'38 checked · resumes in 59s',preparation:{stage:'profiles',checked:38,retry_in:59}})""")
        expect(self.page.locator('.preparation-item')).to_have_text('38 checked · resumes in 59s')

    def test_prepare_never_starts_and_ready_enables_start_without_a_recap(self):
        self.ready()
        self.assertEqual(self.prepares,1);self.assertEqual(self.starts,0)
        expect(self.page.locator('#startBtn')).to_be_enabled();expect(self.page.locator('#prepareBtn')).to_have_text('Prepare again')
        expect(self.page.locator('#sendRunStatus')).to_contain_text('Prepared')
        expect(self.page.locator('.send-run-context')).to_have_text('Ready for review')
        expect(self.page.locator('[data-user-count]')).to_have_text('1')
        expect(self.page.locator('#recipientTopCount')).to_be_disabled()
        self.page.get_by_role('button',name='Start send',exact=True).click()
        self.page.wait_for_function('sendRunning&&!sendPrepared&&!sendStarting')
        self.assertEqual(self.starts,1);self.assertEqual(self.prepares,1)
        self.assertEqual(self.page.get_by_role('dialog').count(),0)
        expect(self.page.locator('#cardsView')).to_be_visible()

    def test_duplicate_prepare_clicks_and_stop_are_safe(self):
        self.page.evaluate('async()=>await Promise.all([prepareSend(),prepareSend()])')
        self.assertEqual(self.prepares,1);self.assertEqual(self.starts,0)
        expect(self.page.locator('#startBtn')).to_be_disabled()
        self.page.evaluate('async()=>{await stopSend();await pollSend()}')
        self.assertEqual(self.stops,1)
        expect(self.page.locator('#prepareBtn')).to_be_enabled();expect(self.page.locator('#prepareBtn')).to_have_text('Prepare')
        self.assertEqual(self.starts,0)

    def test_changed_state_shows_error_and_reprepare_is_available(self):
        self.ready();self.stale=True
        self.page.get_by_role('button',name='Start send',exact=True).click()
        expect(self.page.locator('#sendFeedback')).to_contain_text('Prepare again')
        expect(self.page.locator('#prepareBtn')).to_be_enabled()
        self.page.get_by_role('button',name='Prepare again',exact=True).click()
        self.page.wait_for_function('!sendStarting')
        self.assertEqual(self.prepares,2)
        expect(self.page.locator('#startBtn')).to_be_disabled()

    def test_ready_state_is_adopted_and_controls_fit_a_small_window(self):
        self.phase='prepared';self.page.evaluate('sendRunning=false;sendPrepared=false;pollSend()')
        expect(self.page.locator('#usersView')).to_contain_text('MatchedTrader')
        expect(self.page.locator('#startBtn')).to_be_enabled()
        for width in (375,1280):
            self.page.set_viewport_size({'width':width,'height':900})
            self.assertTrue(self.page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
            for id in ('prepareBtn','startBtn','stopBtn'):
                if width<640 and id=='stopBtn':
                    expect(self.page.locator('#stopBtn')).to_be_hidden();continue
                self.page.locator('#'+id).scroll_into_view_if_needed()
                box=self.page.locator('#'+id).bounding_box()
                self.assertGreaterEqual(box['x'],0);self.assertLessEqual(box['x']+box['width'],width)
