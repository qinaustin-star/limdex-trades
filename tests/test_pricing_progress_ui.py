"""Offline, large-run UI checks for comparison prices and execution previews."""
from copy import deepcopy
import unittest
import re
from playwright.sync_api import expect
from core.trade_comparisons import compare_entries
from tests import test_compact_review as fixture
from tests.test_queue_cards import SAMPLES
from tests.test_review_comparisons import POOL, CATALOG


class PricingProgressUiTests(unittest.TestCase):
    setUpClass=classmethod(fixture.CompactReviewTests.setUpClass.__func__)
    tearDownClass=classmethod(fixture.CompactReviewTests.tearDownClass.__func__)
    tearDown=fixture.CompactReviewTests.tearDown
    generate=fixture.CompactReviewTests.generate

    def test_short_provider_suffix_keeps_recipe_keys_and_snapshot_intact(self):
        base=deepcopy(self.recipes['Match 1']);other=deepcopy(base)
        base['generation']={'basis':'rolimons_value'};other['generation']={'basis':'routility_value'}
        names=['UpCrown1~ROL-V~1','UpCrown1~RT-V~2']
        self.recipes=dict(zip(names,[base,other]))
        data=self.progress(count=1,offers=2,active=1)
        for index,row in enumerate(data['cells'][0]['trades']):row.update(name=names[index],status='sending' if index==0 else 'queued',detail='')
        original=deepcopy(data);self.show_progress(data)
        expect(self.page.locator('.progress-offer .queue-name')).to_have_text('UpCrown1-R')
        expect(self.page.locator('.progress-offer [data-loop-item]')).not_to_have_count(0)
        self.page.locator('[data-expand]').click()
        expect(self.page.locator('.progress-offer .queue-name')).to_have_text(['UpCrown1-R','UpCrown1-U'])
        self.assertEqual(self.page.locator('.progress-offer-heading .source-icon').evaluate_all('images=>images.map(image=>image.getAttribute("aria-label"))'),['Rolimons Value','RoUtility Value'])
        self.assertEqual(data,original)
        self.assertEqual(set(self.recipes),set(names))
        self.page.locator('.progress-toolbar input').fill('UpCrown1-U')
        expect(self.page.locator('.progress-recipient')).to_have_count(1)
        self.assertEqual(self.page.evaluate("[...TradeCellUI.displayNames(['UpCrown1~ROL-V~1','UpCrown1~RT-V~2','UpCrown1~RT-USD~3']).values()]"),['UpCrown1-R','UpCrown1-U','UpCrown1-$'])

    def test_short_provider_suffix_remains_visible_when_a_long_name_is_truncated(self):
        base='Up'+('VeryLongGoldenCrown'*8)+'1'
        names=[base+'~ROL-V~1',base+'~RT-V~2']
        self.recipes={name:deepcopy(self.recipes['Match 1']) for name in names}
        data=self.progress(count=1,offers=2,active=1)
        for index,row in enumerate(data['cells'][0]['trades']):row.update(name=names[index],detail='')
        self.page.set_viewport_size({'width':320,'height':900});self.show_progress(data)
        self.page.locator('[data-expand]').click()
        variant=self.page.locator('.trade-name-source').last;expect(variant).to_be_visible()
        self.assertTrue(variant.evaluate("el=>{const box=el.getBoundingClientRect(),parent=el.parentElement.getBoundingClientRect();return box.width>0&&box.left>=parent.left&&box.right<=parent.right;}"))
        expect(self.page.locator('.progress-offer .queue-name').last).to_have_attribute('title',base+'-U')

    def setUp(self):
        fixture.CompactReviewTests.setUp(self)
        self.errors=[];self.page.on('pageerror',lambda e:self.errors.append(str(e)))
        self.comparisons=[];self.fail_prices=False;self.recipe_requests=0;self.recipe_run=101
        self.jobs={'phase':'idle','cells':[]}
        self.recipes={}
        for i in range(40):
            entry=deepcopy(SAMPLES[(i%5)+1]);entry['group_name']='Match '+str(i+1)
            entry['reviewItems']={'101':{'name':'Azure Crown'},'202':{'name':'Rare Crown'},'303':{'name':'Silver Bundle'},'404':{'name':'Winter Hat'}}
            self.recipes[entry['group_name']]=entry
        self.page.route('**/api/review/compare',self.compare)
        self.page.route('**/api/send/recipes',self.recipe_response)
        self.page.route('**/api/send/status',lambda route:route.fulfill(json={'running':False,'trades_sent':0}))
        self.page.route('**/api/send/jobs',lambda route:route.fulfill(json=self.jobs))

    def compare(self,route):
        body=route.request.post_data_json;self.comparisons.append(body)
        if self.fail_prices:route.fulfill(status=503,json={'error':'Unavailable'});return
        route.fulfill(json=compare_entries(body['entries'],body['basis'],POOL,CATALOG,{}))

    def recipe_response(self,route):
        self.recipe_requests+=1;route.fulfill(json={'run_id':self.recipe_run,'recipes':self.recipes})

    def set_prices(self,basis):
        button=self.page.locator('#reviewPricing')
        for _ in range(4):
            if button.get_attribute('value')==basis:return
            button.click()
            self.page.wait_for_function("$('reviewPricingStatus').hidden||!$('reviewPricingRetry').hidden")
        self.assertEqual(button.get_attribute('value'),basis)

    def progress(self,count=15,offers=35,active=20,run=101):
        trades=[{'name':'Match '+str(i+1),'desc':'Crown for rare crown','status':'queued','detail':''} for i in range(offers)]
        if 0<=active<offers:trades[active]['status']='sending'
        if offers>1:trades[0].update(status='failed',detail='Request failed: '+('a long diagnostic with <unsafe> text '*8))
        return {'phase':'sending','run_id':run,'sent':3,'avatars':{},'report':[],
                'cells':[{'user_id':str(222+i),'username':'SkylineTrader' if i==0 else 'Trader'+str(i+1),
                          'oldest_days':i+2.1,'state':'active' if i==0 else 'queued','trades':deepcopy(trades if i==0 else trades[:1+(i%4)])} for i in range(count)]}

    def show_progress(self,data):
        self.jobs=data
        self.page.evaluate('data=>{show(4);setSendView("cards",false);ProgressCells.render(data)}',data)
        self.page.wait_for_function("document.querySelector('#cellsGrid .progress-recipient')")
        self.page.wait_for_load_state('networkidle')

    def test_source_switch_preserves_recipes_native_stats_and_custom_trades(self):
        self.generate()
        original=self.page.evaluate('JSON.stringify(state.pricing.resultContributions)')
        native=self.page.locator('[data-stat=value]').first.get_attribute('title')
        self.set_prices('rolimons_value')
        expect(self.page.locator('[data-stat=value]').first).to_have_attribute('title','Value: 2,100 → 2,500')
        self.assertEqual(self.page.evaluate('JSON.stringify(state.pricing.resultContributions)'),original)
        self.set_prices('routility_value')
        expect(self.page.locator('[data-stat=value]').first).to_have_attribute('title','Value: 2,300 → 2,400')
        self.set_prices('routility_usd')
        expect(self.page.locator('[data-stat=usd]').first).to_have_attribute('title','USD: — → $2.75')
        expect(self.page.locator('[data-stat=overpay]').first).to_have_text('—')
        self.set_prices('native')
        expect(self.page.locator('[data-stat=value]').first).to_have_attribute('title',native)
        self.assertEqual(self.page.evaluate('JSON.stringify(state.pricing.resultContributions)'),original)
        self.assertFalse(self.errors,self.errors)

    def test_comparison_batches_are_bounded_and_failure_has_explicit_retry(self):
        self.generate()
        self.page.evaluate("""()=>{const original=state.results[0];state.pricing.resultContributions=Array.from({length:2000},(_,i)=>
          ({...original,contributionId:'test-'+i,group_name:'Trade '+(i+1),payload:{...original.payload,robux_added:i}}));
          state.results=PricingState.visible(state.pricing.resultContributions);renderReview()}""")
        self.set_prices('rolimons_value')
        self.comparisons=[]
        self.fail_prices=True;self.set_prices('routility_value')
        expect(self.page.locator('#reviewPricingRetry')).to_be_visible()
        size=self.page.locator('#reviewList .trade-row').count()
        self.assertEqual(len(self.comparisons),1);self.assertEqual(len(self.comparisons[0]['entries']),size)
        self.fail_prices=False;self.page.locator('#reviewPricingRetry').click()
        expect(self.page.locator('#reviewPricingStatus')).to_be_hidden()
        self.page.locator('#reviewNext').click()
        expect(self.page.locator('#reviewPageStatus')).to_have_text(f'Page 2 of {(2000+size-1)//size}')
        self.page.wait_for_function("$('reviewPricingStatus').hidden")
        self.assertEqual(len(self.comparisons),3)
        self.page.locator('#reviewSearch').fill('Trade 2000')
        expect(self.page.locator('#reviewCount')).to_have_text('1 / 2,000')
        self.page.wait_for_function("$('reviewPricingStatus').hidden")
        self.assertEqual(len(self.comparisons[-1]['entries']),1)

    def test_progress_large_runs_expand_without_losing_active_trade_and_search_all(self):
        data=self.progress(count=1000);self.show_progress(data)
        expect(self.page.locator('[data-recipient-count]')).to_have_text('1,000')
        self.assertTrue(self.page.locator('[data-range]').evaluate('el=>el.getBoundingClientRect().width<=1'))
        self.assertTrue(self.page.evaluate("$('sendingPrices').nextElementSibling.matches('[data-recipient-count]')"))
        first=self.page.locator('.progress-recipient').first
        expect(self.page.locator('.progress-recipient')).to_have_count(6)
        self.assertTrue(self.page.locator('.progress-offer').evaluate_all("cards=>cards.every(card=>card.querySelectorAll('.trade-gain').length===1)"))
        expect(first.locator('.progress-offer')).to_have_count(1)
        self.assertEqual(first.locator('.queue-name').all_text_contents(),['Match 21'])
        expect(first.locator('.st-sending')).to_have_count(1)
        first.get_by_role('button',name='Show all 35 trades').click()
        expect(first.locator('.progress-offer')).to_have_count(13)
        first.get_by_role('button',name='Next trades for SkylineTrader',exact=True).click()
        expect(first.locator('.progress-offer')).to_have_count(12)
        expect(first.locator('.st-sending')).to_have_count(1)
        self.page.evaluate('data=>ProgressCells.render(data)',data)
        expect(first.locator('[data-expand]')).to_have_attribute('aria-expanded','true')
        self.assertIn('13–24',first.inner_text())
        self.page.locator('.progress-toolbar input').fill('Trader1000')
        expect(self.page.locator('[data-recipient-count]')).to_have_text('1 / 1,000')
        expect(self.page.locator('.progress-recipient')).to_have_count(1)
        expect(self.page.locator('.progress-person')).to_contain_text('Trader1000')
        self.page.evaluate('data=>ProgressCells.render(data)',data)
        expect(self.page.locator('.progress-toolbar input')).to_be_focused()
        self.assertEqual(self.recipe_requests,1)
        self.page.locator('.progress-toolbar input').fill('')
        expect(self.page.locator('.progress-person').first).to_contain_text('SkylineTrader')
        self.assertFalse(self.errors,self.errors)

    def test_recipient_counts_and_side_by_side_trade_sizes_stay_consistent(self):
        data=self.progress(count=6,offers=5,active=4)
        for cell in data['cells']:
            for trade in cell['trades']:trade['detail']=''
        self.show_progress(data)
        expect(self.page.locator('[data-follow],.progress-state,.progress-expand')).to_have_count(0)
        expect(self.page.locator('.progress-counts').first).to_have_text('3 queued · 1 failed')
        expect(self.page.locator('.progress-person').first).not_to_contain_text('In progress')
        heights=self.page.locator('.progress-offer').evaluate_all('cards=>cards.map(card=>card.getBoundingClientRect().height)')
        self.assertLess(max(heights)-min(heights),1,heights)
        widths=self.page.locator('.progress-offer').evaluate_all('cards=>cards.map(card=>card.getBoundingClientRect().width)')
        self.assertLess(max(widths)-min(widths),1,widths)
        expect(self.page.locator('.progress-recipient').first.locator('.st-sending')).to_have_count(1)
        colors=self.page.locator('.progress-offer .badge-st').evaluate_all('nodes=>nodes.filter(el=>el.classList.contains("st-sending")||el.classList.contains("st-failed")).map(el=>({color:getComputedStyle(el).color,background:getComputedStyle(el).backgroundColor}))')
        self.assertTrue(colors)
        self.assertTrue(all(row['color']=='rgb(255, 255, 255)' and row['background']!='rgba(0, 0, 0, 0)' for row in colors),colors)

    def test_scrolling_away_pauses_follow_and_returning_to_top_resumes_without_a_button(self):
        self.page.set_viewport_size({'width':800,'height':650})
        data=self.progress(count=30,offers=4,active=1)
        for cell in data['cells']:
            for trade in cell['trades']:trade['detail']=''
        self.show_progress(data)
        pane=self.page.locator('#cardsView');pane.hover()
        self.page.mouse.wheel(0,300)
        self.page.wait_for_function("$('cardsView').scrollTop>80")
        data['cells'][0]['state']='done';data['cells'][12]['state']='active'
        self.jobs=data;self.page.evaluate('data=>ProgressCells.render(data)',data)
        expect(self.page.locator('[data-range]')).to_have_text('1–6 of 30')
        self.page.mouse.wheel(0,-2000)
        expect(self.page.locator('[data-range]')).to_have_text('13–18 of 30')
        expect(self.page.locator('.progress-person').first).to_contain_text('Trader13')
        self.assertFalse(self.errors,self.errors)

    def test_review_source_button_cycles_with_spin_and_keyboard(self):
        self.generate();button=self.page.locator('#reviewPricing')
        expect(button).to_have_attribute('value','native')
        button.focus();button.press('Enter')
        expect(button).to_have_attribute('value','rolimons_value')
        expect(button.locator('img')).to_have_class(re.compile(r'\bspin-source\b'))
        expect(button).to_have_attribute('aria-label','Review prices: Rolimons Value. Activate to show RoUtility Value.')
        button.press('Space');expect(button).to_have_attribute('value','routility_value')
        self.set_prices('native');expect(button.locator('img')).to_have_attribute('src','/static/native-prices.svg')

    def test_preview_item_counts_robux_reason_state_and_small_window_fit(self):
        data=self.progress(count=4,offers=4,active=3);self.show_progress(data)
        first=self.page.locator('.progress-recipient').first
        first.locator('[data-expand]').click()
        first.locator('.progress-reason summary').click()
        self.page.evaluate('data=>ProgressCells.render(data)',data)
        expect(first.locator('.progress-reason')).to_have_attribute('open','')
        self.assertEqual(self.page.locator('#cellsGrid unsafe').count(),0)
        for width in (375,640,960,1280,1600):
            for theme in ('dark','light'):
                self.page.set_viewport_size({'width':width,'height':1000})
                self.page.evaluate('theme=>document.documentElement.dataset.theme=theme',theme)
                self.page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
                self.assertTrue(self.page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                geometry=self.page.locator('.progress-offer').evaluate_all("""cards=>cards.map(card=>{
                  const box=card.getBoundingClientRect();return {overflow:card.scrollWidth-card.clientWidth,
                    outside:[...card.querySelectorAll('[data-loop-item],.badge-st')].map(el=>{
                      const b=el.getBoundingClientRect();return {selector:el.className||el.tagName,
                        left:box.left-b.left,right:b.right-box.right};
                    }).filter(b=>b.left>0||b.right>0)};})""")
                self.assertTrue(all(card['overflow']<=0 and not card['outside'] for card in geometry),
                                (width,theme,geometry))
        self.assertGreater(self.page.locator('#cellsGrid .queue-money').count(),0)

    def test_collapsed_preview_advances_with_current_trade_and_handles_the_last_trade(self):
        data=self.progress(count=1,offers=5,active=1);self.show_progress(data)
        names=self.page.locator('.progress-recipient .queue-name')
        self.assertEqual(names.all_text_contents(),['Match 2'])
        for theme in ('dark','light'):
            self.page.evaluate('theme=>document.documentElement.dataset.theme=theme',theme)
            colors=self.page.evaluate("({sending:getComputedStyle(document.querySelector('.badge-st.st-sending')).backgroundColor,red:getComputedStyle($('stopBtn')).backgroundColor})")
            self.assertEqual(colors['sending'],colors['red'])
        data['cells'][0]['trades'][1]['status']='sent'
        data['cells'][0]['trades'][2]['status']='retry'
        self.jobs=data;self.page.evaluate('data=>ProgressCells.render(data)',data)
        self.assertEqual(names.all_text_contents(),['Match 3'])
        data['cells'][0]['trades'][2]['status']='sent'
        self.page.evaluate('data=>ProgressCells.render(data)',data)
        self.assertEqual(names.all_text_contents(),['Match 4'])
        data['cells'][0]['trades'][3]['status']='sent'
        data['cells'][0]['trades'][4]['status']='sending'
        self.page.evaluate('data=>ProgressCells.render(data)',data)
        self.assertEqual(names.all_text_contents(),['Match 5'])
        self.assertFalse(self.errors,self.errors)

    def test_one_trade_and_missing_recipe_keep_honest_fallback(self):
        self.recipes={};self.show_progress(self.progress(count=1,offers=1,active=0))
        expect(self.page.locator('.progress-offer')).to_have_count(1)
        expect(self.page.locator('.progress-description')).to_have_text('Crown for rare crown')
        expect(self.page.locator('[data-expand]')).to_have_count(0)

    def test_stale_recipe_response_cannot_replace_a_new_run(self):
        held=[]
        self.page.route('**/api/send/recipes',lambda route:held.append(route))
        self.jobs=self.progress(count=1)
        self.page.evaluate('data=>{show(4);setSendView("cards",false);ProgressCells.render(data)}',self.progress(count=1))
        self.page.wait_for_timeout(100)
        self.assertEqual(len(held),1)
        self.recipe_run=202;self.jobs=self.progress(count=1,run=202);self.page.route('**/api/send/recipes',self.recipe_response)
        self.page.evaluate('data=>ProgressCells.render(data)',self.progress(count=1,run=202))
        self.page.wait_for_function("document.querySelector('[data-pricing-status]').hidden")
        held[0].fulfill(json={'run_id':101,'recipes':{'Match 1':{'path':'custom','payload':{'offer':{'999':1},'require':{'998':1}}}}})
        self.page.wait_for_load_state('networkidle')
        expect(self.page.locator('#cellsGrid [data-loop-item="999"]')).to_have_count(0)
        self.assertFalse(self.errors,self.errors)
