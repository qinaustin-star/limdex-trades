"""Gain signs, source switching, and immutable execution previews."""
from copy import deepcopy
import unittest
from playwright.sync_api import expect
from tests import test_match_cards as fixture
from tests import test_pricing_progress_ui as sending_fixture


class TradeGainsTests(unittest.TestCase):
    setUpClass=fixture.MatchCardsTests.__dict__['setUpClass']
    tearDownClass=fixture.MatchCardsTests.__dict__['tearDownClass']
    setUp=fixture.MatchCardsTests.setUp
    tearDown=fixture.MatchCardsTests.tearDown
    compare=fixture.MatchCardsTests.compare
    recipe_response=fixture.MatchCardsTests.recipe_response
    show_progress=sending_fixture.PricingProgressUiTests.show_progress
    def show_matches(self):
        row=self.data['preview'][0]['trades'][0]
        self.recipes={row['type']:{'path':'custom','payload':{'offer':{'101':2},'require':{'202':1},'offer_robux':100},'pricing':deepcopy(row['pricing'])}}
        self.recipe_run=getattr(self,'display_run',100)+1;self.display_run=self.recipe_run
        self.show_progress({'phase':'sending','run_id':self.recipe_run,'avatars':{},'cells':[{'user_id':'222','username':'MatchedTrader','oldest_days':4.2,'state':'active','trades':[{'name':row['type'],'status':'sending','detail':''}]}]})

    def test_net_gain_uses_give_denominator_and_exact_decimals(self):
        examples=[('100','125',False,'+25','+25.00%','gain'),
                  ('125','100',False,'−25','−20.00%','loss'),
                  ('0.10','0.30',True,'+$0.20','+200.00%','gain'),
                  ('0','12',False,'+12',None,'gain'),
                  (None,'12',False,'—',None,'unavailable')]
        for give,get,usd,text,pct,kind in examples:
            result=self.page.evaluate('args=>TradeGains.difference(...args)',[give,get,usd])
            self.assertEqual(result,{'text':text,'percent':pct,'kind':kind})
        self.assertEqual(self.page.evaluate("TradeGains.difference('9007199254740993','9007199254740994').text"),'+1')

    def test_upgrade_overpay_shows_a_flat_red_net_loss(self):
        trade=self.data['preview'][0]['trades'][0]
        trade['type']='Crown upgrade'
        trade['pricing'].update(offer_display_value='26000',request_display_value='25000')
        self.show_matches();badge=self.page.locator('.trade-gain')
        expect(badge).to_have_class('trade-gain loss')
        expect(badge).to_contain_text('−1,000')
        expect(badge).to_contain_text('−3.85%')
        style=badge.evaluate("el=>({border:getComputedStyle(el).borderTopWidth,shadow:getComputedStyle(el).boxShadow,background:getComputedStyle(el).backgroundColor})")
        self.assertEqual(style,{'border':'0px','shadow':'none','background':'rgb(182, 55, 76)'})
        trade['pricing'].update(offer_display_value='25000',request_display_value='26000')
        self.show_matches()
        expect(badge).to_have_class('trade-gain gain')
        self.assertEqual(badge.evaluate("el=>getComputedStyle(el).borderTopWidth"),'0px')
        self.assertEqual(badge.evaluate("el=>getComputedStyle(el).backgroundColor"), 'rgb(31, 121, 55)')

    def test_provider_cycles_reprice_display_without_editing_prepared_matches(self):
        self.show_matches();original=deepcopy(self.data)
        self.page.evaluate('window.beforeQueue=JSON.stringify(state.pricing.queueContributions)')
        button=self.page.locator('#sendingPrices')
        for basis,amount,pct in [('rolimons_value','+400','+19.05%'),('routility_value','+100','+4.35%')]:
            button.click();expect(button).to_have_attribute('value',basis)
            self.page.wait_for_function("document.querySelector('.progress-toolbar .trade-price-status').hidden")
            expect(self.page.locator('.progress-offer [data-gain$="value"]')).to_contain_text(amount)
            expect(self.page.locator('.progress-offer [data-gain$="value"]')).to_contain_text(pct)
            expect(self.page.locator('.progress-offer .trade-gain')).to_have_count(1)
            expect(self.page.locator('.progress-offer .queue-preview')).to_have_count(1)
        self.assertEqual([body['basis'] for body in self.comparisons],['rolimons_value','routility_value'])
        calls=len(self.comparisons)
        self.page.evaluate('data=>renderUsersPreview(data)',self.data)
        self.page.wait_for_load_state('networkidle');self.assertEqual(len(self.comparisons),calls)
        button.click();expect(button).to_have_attribute('value','routility_usd')
        self.page.wait_for_function("document.querySelector('.progress-toolbar .trade-price-status').hidden")
        expect(self.page.locator('.progress-offer [data-gain=usd]')).to_contain_text('—')
        button.click();expect(button).to_have_attribute('value','native')
        expect(self.page.locator('.progress-offer [data-gain="rolimons value"]')).to_contain_text('+100')
        self.assertEqual(self.data,original)
        self.assertTrue(self.page.evaluate('beforeQueue===JSON.stringify(state.pricing.queueContributions)'))
        self.assertFalse(self.errors,self.errors)

    def test_unavailable_source_can_retry_without_fabricating_a_gain(self):
        self.show_matches();self.fail_prices=True;self.page.locator('#sendingPrices').click()
        expect(self.page.locator('.progress-toolbar .trade-price-retry')).to_be_visible()
        expect(self.page.locator('.progress-offer [data-gain$="value"]')).to_have_class('trade-gain unavailable')
        self.fail_prices=False;self.page.locator('.progress-toolbar .trade-price-retry').click()
        self.page.wait_for_function("document.querySelector('.progress-toolbar .trade-price-status').hidden")
        expect(self.page.locator('.progress-offer [data-gain$="value"]')).to_have_class('trade-gain gain')

    def test_late_provider_response_cannot_replace_the_new_source(self):
        self.show_matches();held=[]
        def compare(route):
            if route.request.post_data_json['basis']=='rolimons_value':held.append(route)
            else:self.compare(route)
        self.page.route('**/api/review/compare',compare)
        with self.page.expect_request('**/api/review/compare'):
            self.page.locator('#sendingPrices').click()
        expect(self.page.locator('.trade-gain')).to_contain_text('+100')
        self.page.evaluate('window.priceImages=[...document.querySelectorAll("#cellsGrid .queue-items img")]')
        self.page.locator('#sendingPrices').click()
        self.assertEqual(len(held),1)
        held[0].fulfill(json={'basis':'rolimons_value','rows':[{'give':{'amount':'1'},'get':{'amount':'99999'}}]})
        self.page.wait_for_function("document.querySelector('.progress-toolbar .trade-price-status').hidden")
        expect(self.page.locator('#sendingPrices')).to_have_attribute('value','routility_value')
        expect(self.page.locator('.progress-offer [data-gain$="value"]')).to_contain_text('+100')
        self.assertTrue(self.page.evaluate('priceImages.every(image=>image.isConnected)'))
        self.assertFalse(self.errors,self.errors)

    def test_returning_to_recent_providers_does_not_fetch_or_blank_prices(self):
        self.show_matches();button=self.page.locator('#sendingPrices')
        for _ in range(4):
            button.click();self.page.wait_for_function("document.querySelector('.progress-toolbar .trade-price-status').hidden")
        self.assertEqual(len(self.comparisons),3)
        for _ in range(4):
            button.click();self.page.wait_for_function("document.querySelector('.progress-toolbar .trade-price-status').hidden")
        self.assertEqual(len(self.comparisons),3)
