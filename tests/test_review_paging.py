"""Review must search all proposals while rendering only one page."""
import unittest
from playwright.sync_api import expect
from tests import test_compact_review as fixture


class ReviewPagingTests(unittest.TestCase):
    setUpClass=classmethod(fixture.CompactReviewTests.setUpClass.__func__)
    tearDownClass=classmethod(fixture.CompactReviewTests.tearDownClass.__func__)
    setUp=fixture.CompactReviewTests.setUp
    tearDown=fixture.CompactReviewTests.tearDown

    review_action=fixture.CompactReviewTests.review_action

    def bulk(self,count=2000):
        self.page.evaluate("""count=>{
          state.pricing.resultContributions=Array.from({length:count},(_,index)=>({
            path:'upgrade',group_name:'Review batch '+(index+1),contributionId:'review-'+index,
            generation:{basis:'rolimons_value'},payload:{give_ids:[101],get_id:202,robux_added:index+1},
            review:{give_names:['Azure crown'],get_name:'Rare crown',give_value:1200,get_value:1300,
              give_rap:1000,get_rap:1100,robux_added:index+1,overpay_pct:.0833,avg_demand:3}}));
          state.results=PricingState.visible(state.pricing.resultContributions);show(3);
        }""",count)
        expect(self.page.locator('#reviewList .trade-row')).to_have_count(min(count,60))

    def test_large_review_is_compact_paged_and_searches_off_page(self):
        self.bulk()
        expect(self.page.locator('#reviewCount')).to_have_text('2,000')
        expect(self.page.locator('#reviewRange')).to_have_text('1\u201360 of 2,000')
        self.page.get_by_role('button',name='Next Review page',exact=True).click()
        expect(self.page.locator('#reviewList .tline').first).to_have_text('61')
        search=self.page.locator('#reviewSearch');search.fill('batch 2000')
        expect(self.page.locator('#reviewList .trade-row')).to_have_count(1)
        expect(self.page.locator('#reviewList .tline')).to_have_text('2000')
        expect(self.page.get_by_role('button',name='Actions for Review trade 2000',exact=True)).to_be_visible()
        for query in ['FX','202','  AZURE   CROWN  ']:
            search.fill(query)
            expect(self.page.locator('#reviewCount')).to_have_text('2,000 / 2,000')
            expect(self.page.locator('#reviewList .trade-row')).to_have_count(60)
        search.fill('<img src=x onerror=window.reviewInjected=true>')
        expect(self.page.locator('#reviewNoMatch')).to_be_visible()
        self.assertFalse(self.page.evaluate('Boolean(window.reviewInjected)'))
        search.fill('')
        expect(self.page.locator('#reviewList .tline').first).to_have_text('1')

    def test_search_hydrates_off_page_names_and_both_source_aliases(self):
        lookups=[]
        def lookup(route):
            body=route.request.post_data_json;lookups.append(body)
            route.fulfill(json={'rows':[{'id':int(id),'name':'Hidden opal helmet' if str(id)=='999991' else 'Fixture',
                                        'acronym':'OPALX' if str(id)=='999991' else '',
                                        'search_aliases':['rthelmet'] if str(id)=='999991' else []}
                                       for id in body['ids']]})
        self.page.route('**/api/catalog/lookup',lookup)
        self.bulk(121)
        self.page.evaluate("state.results[120].payload.get_id=999991;state.results=[...state.results];renderReview()")
        for query in ['hidden opal','OPALX','rthelmet','999991']:
            self.page.locator('#reviewSearch').fill(query)
            expect(self.page.locator('#reviewList .trade-row')).to_have_count(1)
            expect(self.page.locator('#reviewList .tline')).to_have_text('121')
        self.assertTrue(any(body.get('include_images') is False and '999991' in body['ids'] for body in lookups))
        self.assertTrue(all(len(body['ids'])<=100 for body in lookups))

    def test_page_and_filtered_edits_target_the_original_trade_and_preserve_order(self):
        self.bulk(121)
        self.page.get_by_role('button',name='Next Review page',exact=True).click()
        self.review_action(61,'Edit')
        expect(self.page.locator('#cName')).to_have_value('Review batch 61')
        self.page.locator('#cName').fill('Edited sixty one')
        self.page.locator('#cRobux').fill('4000')
        self.page.locator('#cSubmit').click()
        expect(self.page.locator('#customModal')).to_be_hidden()
        self.assertEqual(self.page.evaluate('state.results[60].group_name'),'Edited sixty one')
        self.assertEqual(self.page.evaluate('state.results[60].contributionId'),'review-60')
        expect(self.page.get_by_role('button',name='Actions for Review trade 61',exact=True)).to_be_focused()
        self.page.locator('#reviewSearch').fill('batch 121')
        self.review_action(121,'Edit')
        expect(self.page.locator('#cName')).to_have_value('Review batch 121')
        self.page.locator('#customModal').get_by_role('button',name='Cancel',exact=True).click()
        self.review_action(121,'Remove')
        expect(self.page.locator('#reviewNoMatch')).to_be_visible()
        self.assertEqual(self.page.evaluate('state.results.length'),120)
        self.assertEqual(self.page.evaluate('state.results[119].contributionId'),'review-119')

    def test_next_stages_every_trade_even_when_search_matches_only_one(self):
        self.bulk()
        self.page.locator('#reviewSearch').fill('batch 2000')
        expect(self.page.locator('#reviewList .trade-row')).to_have_count(1)
        self.page.evaluate('async()=>await queueAll()')
        self.assertEqual(len(self.queued),2000)
        self.assertEqual(self.queued[0]['contributionId'],'review-0')
        self.assertEqual(self.queued[-1]['contributionId'],'review-1999')
        self.assertEqual(self.page.evaluate('state.results.length'),0)


if __name__=='__main__':unittest.main()
