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
        self.page.wait_for_load_state('networkidle')
        # A viewport resize can leave the previous page capacity in place
        # until ResizeObserver's animation frame runs. Measure after fitting
        # the real, settled layout rather than treating no overflow as ready.
        self.page.locator('#v3').evaluate(
            'el=>Promise.all(el.getAnimations().map(animation=>animation.finished))')
        self.page.evaluate("""async()=>{
          await document.fonts.ready;
          ReviewList.fit();
          await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
        }""")
        self.page.wait_for_function("$('reviewScroll').scrollHeight<=$('reviewScroll').clientHeight+1")
        return self.page.locator('#reviewList .trade-row').count()

    def test_large_review_is_compact_paged_and_searches_off_page(self):
        size=self.bulk()
        expect(self.page.locator('#reviewCount')).to_have_text('2,000')
        expect(self.page.locator('#reviewRange')).to_have_count(0)
        expect(self.page.locator('#reviewPageStatus')).to_have_text(f'Page 1 of {(2000+size-1)//size}')
        self.page.get_by_role('button',name='Next Review page',exact=True).click()
        expect(self.page.locator('#reviewList .tline').first).to_have_text(str(size+1))
        search=self.page.locator('#reviewSearch');search.fill('batch 2000')
        expect(self.page.locator('#reviewList .trade-row')).to_have_count(1)
        expect(self.page.locator('#reviewList .tline')).to_have_text('2000')
        expect(self.page.get_by_role('button',name='Actions for Review trade 2000',exact=True)).to_be_visible()
        for query in ['FX','202','  AZURE   CROWN  ']:
            search.fill(query)
            expect(self.page.locator('#reviewCount')).to_have_text('2,000 / 2,000')
            expect(self.page.locator('#reviewList .trade-row')).to_have_count(size)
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
        size=self.bulk(121)
        self.page.get_by_role('button',name='Next Review page',exact=True).click()
        self.review_action(size+1,'Edit')
        expect(self.page.locator('#cName')).to_have_value(f'Review batch {size+1}')
        self.page.locator('#cName').fill('Edited trade')
        self.page.locator('#cRobux').fill('4000')
        self.page.locator('#cSubmit').click()
        expect(self.page.locator('#customModal')).to_be_hidden()
        self.assertEqual(self.page.evaluate('index=>state.results[index].group_name',size),'Edited trade')
        self.assertEqual(self.page.evaluate('index=>state.results[index].contributionId',size),f'review-{size}')
        expect(self.page.get_by_role('button',name=f'Actions for Review trade {size+1}',exact=True)).to_be_focused()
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

    def test_pages_fit_the_viewport_and_resize_preserves_the_visible_trade(self):
        self.bulk()
        for width,height in ((1280,720),(375,844),(1920,1080),(960,540),(320,568),(1440,960)):
            self.page.set_viewport_size({'width':width,'height':height})
            self.page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
            self.page.wait_for_function("$('reviewScroll').scrollHeight<=$('reviewScroll').clientHeight+1")
            geometry=self.page.evaluate("""()=>{
              const box=$('reviewScroll'),grid=$('reviewList'),cell=grid.querySelector('.review-cell'),
                css=getComputedStyle(grid),padding=getComputedStyle(box),gap=parseFloat(css.rowGap)||0,
                available=box.clientHeight-parseFloat(padding.paddingTop)-parseFloat(padding.paddingBottom);
              return {actual:grid.children.length,capacity:Math.min(100,css.gridTemplateColumns.split(' ').length*Math.min(innerWidth>=900?4:100,Math.max(1,Math.floor((available+gap)/(cell.getBoundingClientRect().height+gap))))),
                horizontal:document.documentElement.scrollWidth>innerWidth,last:box.getBoundingClientRect().bottom,footer:$('v3').lastElementChild.getBoundingClientRect().bottom};
            }""")
            self.assertEqual(geometry['actual'],geometry['capacity'],(width,height,geometry))
            self.assertFalse(geometry['horizontal'],(width,height,geometry))
            self.assertLessEqual(geometry['footer'],height+1,(width,height,geometry))
        self.page.locator('#reviewNext').click()
        first=int(self.page.locator('#reviewList .tline').first.inner_text())
        self.page.set_viewport_size({'width':960,'height':720})
        expect(self.page.get_by_role('button',name=f'Actions for Review trade {first}',exact=True)).to_be_visible()
        self.page.wait_for_function("$('reviewScroll').scrollHeight<=$('reviewScroll').clientHeight+1")

    def test_last_page_and_search_do_not_leave_an_empty_page(self):
        size=self.bulk()
        self.bulk(size+1)
        self.page.locator('#reviewNext').click()
        expect(self.page.locator('#reviewList .trade-row')).to_have_count(1)
        self.review_action(size+1,'Remove')
        expect(self.page.locator('#reviewCount')).to_have_text(str(size))
        expect(self.page.locator('#reviewPageStatus')).to_have_text('Page 1 of 1')
        expect(self.page.locator('#reviewPrev')).to_be_disabled()
        expect(self.page.locator('#reviewNext')).to_be_disabled()
        self.page.locator('#reviewSearch').fill('batch 1')
        expect(self.page.locator('#reviewList .tline').first).to_have_text('1')

    def test_original_cell_size_and_footer_position_survive_paging_and_search(self):
        for width,height,row_count in ((1413,880,4),(1440,960,4),(1280,720,3)):
            self.page.set_viewport_size({'width':width,'height':height})
            size=self.bulk(42)
            expect(self.page.locator('#reviewCount')).to_have_text('42')
            expect(self.page.locator('#reviewRange')).to_have_count(0)
            self.assertTrue(self.page.locator('#reviewCount').evaluate("el=>!el.closest('.queue-paging')"))
            cells=self.page.locator('.review-cell')
            positions=cells.evaluate_all('els=>els.map(el=>Math.round(el.getBoundingClientRect().top))')
            self.assertEqual(len(set(positions)),row_count,(width,height,positions))
            original_height=cells.first.bounding_box()['height']
            self.assertGreaterEqual(original_height,145)
            footer=self.page.locator('#v3>.view-footer')
            footer_top=footer.bounding_box()['y']
            self.assertAlmostEqual(footer.bounding_box()['y']+footer.bounding_box()['height'],height-20,delta=1)
            self.assertTrue(cells.evaluate_all("els=>els.every(el=>el.scrollHeight<=el.clientHeight+1&&el.scrollWidth<=el.clientWidth)"))
            self.assertTrue(self.page.locator('#reviewScroll').evaluate('el=>el.scrollHeight<=el.clientHeight+1'))
            self.page.locator('#reviewNext').click()
            expect(self.page.locator('#reviewList .tline').first).to_have_text(str(size+1))
            self.assertAlmostEqual(cells.first.bounding_box()['height'],original_height,delta=.5)
            self.assertAlmostEqual(footer.bounding_box()['y'],footer_top,delta=.5)
            expect(self.page.locator('#reviewCount')).to_have_text('42')
            self.page.locator('#reviewSearch').fill('batch 42')
            expect(self.page.locator('#reviewCount')).to_have_text('1 / 42')
            expect(self.page.locator('.review-cell')).to_have_count(1)
            self.assertAlmostEqual(cells.first.bounding_box()['height'],original_height,delta=.5)
            self.assertAlmostEqual(footer.bounding_box()['y'],footer_top,delta=.5)
            self.page.locator('#reviewSearch').fill('')

    def test_all_step_footers_share_the_lower_bottom_position(self):
        self.bulk(42)
        bottoms=[]
        for step in (1,2,3,4):
            self.page.evaluate('step=>show(step)',step)
            self.page.locator(f'#v{step}').evaluate(
                'el=>Promise.all(el.getAnimations().map(animation=>animation.finished))')
            self.page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
            footer=self.page.locator(f'#v{step}>.view-footer')
            box=footer.bounding_box();bottoms.append(box['y']+box['height'])
        self.assertLess(max(bottoms)-min(bottoms),1,bottoms)


if __name__=='__main__':unittest.main()
