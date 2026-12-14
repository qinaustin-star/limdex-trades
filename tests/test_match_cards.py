"""Prepared match previews use bounded, read-only trade cards on PC and phones."""
from copy import deepcopy
import unittest
from playwright.sync_api import expect
from tests import test_pricing_progress_ui as fixture


def trade(n=0):
    return {'type':'Crown upgrade '+str(n+1),
            'offer':[{'id':'101','name':'Azure Crown','qty':2,'value':1200,'rap':1000,'image':'/static/item-badges/rare.png'}],
            'required':[{'id':'202','name':'Rare Crown','qty':1,'value':2600,'rap':2100,'image':'/static/item-badges/rare.png'}],
            'offering_robux':100,'required_robux':0,
            'pricing':{'display_basis':'rolimons_value','display_source':'Rolimons Value','display_unit':'value',
                       'offer_display_value':'2500','request_display_value':'2600','usd_available':True,
                       'offer_usd':None,'request_usd':'2.75'}}


class MatchCardsTests(unittest.TestCase):
    setUpClass=fixture.PricingProgressUiTests.__dict__['setUpClass']
    tearDownClass=fixture.PricingProgressUiTests.__dict__['tearDownClass']
    tearDown=fixture.PricingProgressUiTests.tearDown
    compare=fixture.PricingProgressUiTests.compare
    recipe_response=fixture.PricingProgressUiTests.recipe_response

    def setUp(self):
        fixture.PricingProgressUiTests.setUp(self)
        self.data={'preview':[{'user_id':'222','username':'MatchedTrader','rank':1,'oldest_days':4.2,
                              'avatar':'/static/item-badges/rare.png','trades':[trade()]}],
                   'item_badges':{'101':['projected'],'202':['rare']}}
        self.page.route('**/api/users/preview',lambda route:route.fulfill(json=self.data))

    def show_matches(self):
        self.page.evaluate("async()=>{show(4);setSendView('users',false);await pollSend();clearInterval(state.pollTimer);state.pollTimer=null}")
        expect(self.page.locator('#usersView .match-recipient').first).to_be_visible()

    def test_users_show_recipient_details_and_name_cells_without_trade_previews(self):
        self.show_matches();card=self.page.locator('.match-recipient').first
        expect(card.locator('.progress-person-name b')).to_have_text('MatchedTrader')
        expect(card.locator('.progress-person-name>span')).to_have_text('Oldest item 4.2 days')
        expect(card.locator('.progress-counts')).to_have_text('1 match')
        expect(card.locator('.loop-position')).to_have_text('#1')
        expect(card.locator('.progress-avatar img')).to_have_count(1)
        expect(card.locator('.user-trade-name')).to_have_text('Crown upgrade 1')
        expect(self.page.locator('#usersView .user-trade,#usersView [data-loop-item],#usersView .queue-preview,#usersView button,#matchItemInfo')).to_have_count(0)
        before=self.page.evaluate('JSON.stringify(state.pricing.queueContributions)')
        self.page.evaluate('data=>{window.matchInput=JSON.stringify(data);renderUsersPreview(data);window.matchInputAfter=JSON.stringify(data)}',self.data)
        self.assertEqual(self.page.evaluate('matchInput'),self.page.evaluate('matchInputAfter'))
        self.assertEqual(before,self.page.evaluate('JSON.stringify(state.pricing.queueContributions)'))
        self.assertFalse(self.errors,self.errors)

    def test_search_toolbar_hides_until_matches_are_loaded(self):
        expect(self.page.locator('.match-toolbar')).to_have_js_property('hidden',True)
        self.show_matches();expect(self.page.locator('.match-toolbar')).to_be_visible()
        self.page.route('**/api/users/preview',lambda route:route.fulfill(status=400,json={'preview':[]}))
        self.page.evaluate('loadUsersPreview(true)');expect(self.page.locator('.match-toolbar')).to_be_hidden()
        expect(self.page.locator('#usersView')).to_have_text('Prepare users')

    def test_user_rows_fit_both_themes_at_all_widths(self):
        self.data['preview'][0]['trades']=[trade(i) for i in range(35)];self.show_matches()
        for width in (320,390,640,960,1280,1600):
            for theme in ('dark','light'):
                self.page.set_viewport_size({'width':width,'height':900})
                self.page.evaluate('theme=>document.documentElement.dataset.theme=theme',theme)
                self.assertTrue(self.page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                self.assertTrue(self.page.locator('.match-recipient').evaluate('el=>el.scrollWidth<=el.clientWidth'),(width,theme))
                expect(self.page.locator('.match-recipient .progress-counts')).to_have_text('35 matches')
                expect(self.page.locator('.user-trade-name')).to_have_count(35)
                expect(self.page.locator('#usersView [data-loop-item],#usersView button')).to_have_count(0)

    def test_all_loaded_users_and_hidden_trade_metadata_remain_searchable(self):
        person=self.data['preview'][0]
        self.data['trades_by_name']={str(n):trade(n) for n in range(35)}
        person=deepcopy(person);person.pop('trades');person['trade_types']=list(self.data['trades_by_name'])
        self.data['preview']=[{**deepcopy(person),'user_id':str(1000+i),'username':'Trader'+str(i+1),'rank':i+1} for i in range(2000)]
        self.data['preview_truncated']=True;self.show_matches()
        expect(self.page.locator('[data-user-count]')).to_have_text('2,000')
        self.assertTrue(self.page.locator('[data-match-range]').evaluate('el=>el.getBoundingClientRect().width<=1'))
        self.page.wait_for_load_state('networkidle')
        self.page.wait_for_function("$('recipientsPane').scrollHeight<=$('recipientsPane').clientHeight+1")
        self.assertGreater(self.page.locator('#usersView .match-recipient').count(),0)
        self.assertLessEqual(self.page.locator('#usersView .match-recipient').count(),100)
        first=self.page.locator('.match-recipient').first
        expect(first.locator('.progress-counts')).to_have_text('35 matches')
        expect(first.locator('.user-trade,button')).to_have_count(0)
        expect(self.page.locator('#sendStatus')).to_be_empty()
        self.page.locator('.match-toolbar input').fill('Trader2000 crown 35')
        expect(self.page.locator('[data-user-count]')).to_have_text('1 / 2,000')
        expect(self.page.locator('#usersView .match-recipient')).to_have_count(1)
        expect(self.page.locator('#usersView .progress-person-name')).to_contain_text('Trader2000')
        self.assertFalse(self.errors,self.errors)

    def test_users_fill_the_available_height_and_remain_searchable_after_paging(self):
        person=deepcopy(self.data['preview'][0])
        self.data['preview']=[{**deepcopy(person),'user_id':str(1000+i),'username':'Trader'+str(i+1),'rank':i+1} for i in range(2000)]
        self.show_matches();self.page.wait_for_load_state('networkidle')
        for width,height in ((1440,960),(1280,720),(375,844),(960,900)):
            self.page.set_viewport_size({'width':width,'height':height})
            self.page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
            self.page.wait_for_function("$('recipientsPane').scrollHeight<=$('recipientsPane').clientHeight+1")
            geometry=self.page.evaluate("""()=>{
              const pane=$('recipientsPane'),cards=[...$('usersView').children],last=cards.at(-1).getBoundingClientRect();
              return {gap:pane.getBoundingClientRect().bottom-last.bottom,card:last.height,count:cards.length,
                horizontal:pane.scrollWidth>pane.clientWidth};
            }""")
            self.assertLess(geometry['gap'],geometry['card']+12,(width,height,geometry))
            self.assertFalse(geometry['horizontal'],(width,height,geometry))
            if width==1440:self.assertGreater(geometry['count'],12)
        size=self.page.locator('.match-recipient').count()
        self.page.get_by_role('button',name='Next users',exact=True).click()
        expect(self.page.locator('.match-recipient .loop-position').first).to_have_text('#'+str(size+1))
        self.page.locator('.match-toolbar input').fill('Trader2000')
        expect(self.page.locator('.match-recipient')).to_have_count(1)
        expect(self.page.locator('.progress-person-name b')).to_have_text('Trader2000')
        self.assertFalse(self.errors,self.errors)

    def test_compact_snapshot_resolves_shared_trades_and_preserves_images(self):
        person=self.data['preview'][0];person.pop('trades');person['trade_types']=['Shared crown trade']
        shared=trade();shared['type']='Shared crown trade';self.data['trades_by_name']={'Shared crown trade':shared}
        self.show_matches();expect(self.page.locator('.progress-counts')).to_have_text('1 match')
        expect(self.page.locator('#usersView .user-trade,#usersView [data-loop-item]')).to_have_count(0)
        self.page.evaluate('window.userImages=[...document.querySelectorAll("#usersView img")]')
        self.page.evaluate('data=>renderUsersPreview(data)',self.data)
        self.assertTrue(self.page.evaluate('userImages.every(image=>image.isConnected)'))
        self.page.locator('.match-toolbar input').fill('shared')
        expect(self.page.locator('.match-recipient')).to_have_count(1)

    def test_mixed_name_list_heights_keep_page_boundaries_stable(self):
        person=deepcopy(self.data['preview'][0])
        self.data['preview']=[{**deepcopy(person),'user_id':str(1000+i),'username':'Trader'+str(i+1),'rank':i+1,
                              'trades':[trade(j) for j in range(35 if i==18 else 1)]} for i in range(100)]
        self.show_matches();self.page.wait_for_load_state('networkidle')
        counts=self.page.evaluate("""async()=>{
          const counts=[];for(let i=0;i<12;i++){await new Promise(requestAnimationFrame);counts.push(document.querySelectorAll('.match-recipient').length);}return counts;
        }""")
        self.assertEqual(len(set(counts)),1,counts)
        self.assertTrue(self.page.locator('#recipientsPane').evaluate('el=>el.scrollHeight<=el.clientHeight+1'))
        first_size=counts[0]
        self.page.get_by_role('button',name='Next users',exact=True).click()
        expect(self.page.locator('.match-recipient .loop-position').first).to_have_text('#'+str(first_size+1))
        self.page.get_by_role('button',name='Previous users',exact=True).click()
        expect(self.page.locator('.match-recipient .loop-position').first).to_have_text('#1')
        self.assertFalse(self.errors,self.errors)

    def test_first_paint_already_fits_a_tall_row_at_the_page_edge(self):
        self.show_matches()
        person=deepcopy(self.data['preview'][0])
        rows=[{**person, 'user_id':str(1000+i), 'rank':i+1,
               'trades':[trade(j) for j in range(35 if i==18 else 1)]} for i in range(100)]
        metrics=self.page.evaluate("""async rows=>{
          MatchCards.render({preview:rows},'mixed-first-paint');
          const pane=$('recipientsPane'), count=()=>$('usersView').childElementCount;
          const initial=count(), overflow=pane.scrollHeight-pane.clientHeight;
          await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
          return {initial,settled:count(),overflow};
        }""",rows)
        self.assertGreater(metrics['initial'],12,metrics)
        self.assertLessEqual(metrics['overflow'],1,metrics)
        self.assertEqual(metrics['initial'],metrics['settled'],metrics)

    def test_users_search_accepts_the_same_short_provider_names_as_sending(self):
        first=deepcopy(self.data['preview'][0]);second=deepcopy(first)
        first['trades'][0]['type']='UpCrown1~ROL-V~1'
        second.update(user_id='333',username='OtherTrader');second['trades'][0]['type']='UpCrown1~RT-V~2'
        self.data['preview']=[first,second];self.show_matches()
        self.page.locator('.match-toolbar input').fill('UpCrown1-U')
        expect(self.page.locator('.match-recipient')).to_have_count(1)
        expect(self.page.locator('.match-recipient .progress-person-name b')).to_have_text('OtherTrader')
        expect(self.page.locator('#usersView .user-trade')).to_have_count(0)

    def test_matched_trade_names_are_cells_that_wrap_and_keep_short_sources(self):
        names=['UpSTF1~ROL-V~1','UpSTF1~RT-V~2','UpSTF1~RT-USD~3','DownValk1~ROL-V~4','DownCF1~RT-V~5','UpCWHP1~ROL-V~6','DownSSH1~ROL-V~7','UpVesp1~RT-V~8']
        self.data['preview'][0]['trades']=[{**trade(i),'type':name} for i,name in enumerate(names)]
        original=deepcopy(self.data);self.page.set_viewport_size({'width':1440,'height':900});self.show_matches()
        cells=self.page.locator('.user-trade-name')
        expect(cells).to_have_text(['UpSTF1-R','UpSTF1-U','UpSTF1-$','DownValk1-R','DownCF1-U','UpCWHP1-R','DownSSH1-R','UpVesp1-U'])
        self.assertGreater(len(set(cells.evaluate_all('els=>els.map(el=>Math.round(el.getBoundingClientRect().top))'))),1)
        for width in (320,390,960,1440):
            self.page.set_viewport_size({'width':width,'height':900})
            self.assertTrue(self.page.locator('.user-trade-names').evaluate('el=>el.scrollWidth<=el.clientWidth'))
            expect(self.page.locator('#usersView [data-loop-item],#usersView .queue-preview,#usersView button')).to_have_count(0)
        self.assertEqual(self.data,original)
