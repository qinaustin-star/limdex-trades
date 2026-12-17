"""Review cell regressions: full comparisons, menus, item metadata, and dense layouts."""
import unittest
from playwright.sync_api import expect
from tests import test_compact_review as fixture


class ReviewCellTests(unittest.TestCase):
    setUpClass=classmethod(fixture.CompactReviewTests.setUpClass.__func__)
    tearDownClass=classmethod(fixture.CompactReviewTests.tearDownClass.__func__)
    setUp=fixture.CompactReviewTests.setUp
    tearDown=fixture.CompactReviewTests.tearDown
    generate_mixed=fixture.CompactReviewTests.generate_mixed
    generate=fixture.CompactReviewTests.generate
    review_action=fixture.CompactReviewTests.review_action

    def test_average_demand_stays_numeric_even_when_the_average_is_a_whole_number(self):
        self.generate();self.page.wait_for_load_state('networkidle')
        for score,label in [(0,'0'),(1,'1'),(2,'2'),(3,'3'),(4,'4'),(2.333,'2.333')]:
            self.page.evaluate("score=>{state.pricing.resultContributions[0].review.avg_demand=score;state.results=PricingState.visible(state.pricing.resultContributions);renderReview()}",score)
            expect(self.page.locator('[data-stat=demand]')).to_have_text(label)
            self.assertEqual(self.page.evaluate('state.pricing.resultContributions[0].review.avg_demand'),score)
        self.page.evaluate("()=>{state.pricing.resultContributions[0].review.avg_demand=3;state.results=PricingState.visible(state.pricing.resultContributions);renderReview()}")
        self.page.locator('#reviewSearch').fill('3')
        expect(self.page.locator('.review-cell')).to_have_count(1)

    def test_fast_hover_shows_usd_and_all_public_demand_labels(self):
        self.generate()
        self.page.wait_for_load_state('networkidle')
        self.page.evaluate("state.displayValueBasis='routility_value';state.pricingCatalog['101'].usd='1.25'")
        item=self.page.locator('.review-cell [data-loop-item="101"]').first
        self.page.evaluate("""()=>{
          const tip=$('reviewItemInfo');window.hoverDelay=null;
          new MutationObserver(()=>{if(!tip.hidden&&hoverDelay===null)hoverDelay=performance.now()-hoverStarted;}).observe(tip,{attributes:true,attributeFilter:['hidden']});
          window.hoverStarted=0;document.querySelector('.review-cell [data-loop-item="101"]').addEventListener('pointerover',()=>{hoverStarted=performance.now();},{once:true});
        }""")
        item.hover();expect(self.page.locator('#reviewItemInfo')).to_be_visible()
        self.assertLess(self.page.evaluate('hoverDelay'),250)
        expect(self.page.locator('#reviewItemInfo [data-info=usd]')).to_have_text('$1.25')
        for label in ('Very Low','Low','Normal','High','Very High','Rare','Demand Rare','Low Demand Rare'):
            self.page.evaluate("label=>{state.pricingCatalog['101'].demand=label;renderReview()}",label)
            expect(self.page.locator('#reviewItemInfo [data-info=demand]')).to_have_text(label)
        self.page.locator('#reviewItemInfoSource').click()
        expect(self.page.locator('#reviewItemInfo [data-info=usd]')).to_be_visible()
        expect(self.page.locator('#reviewItemInfo [data-info=usd]')).to_have_text('$1.25')

    def test_demand_label_aligns_with_numbers_and_projected_flag_belongs_to_its_item(self):
        self.generate()
        self.page.evaluate("""()=>{
          Object.assign(state.pricing.resultContributions[0].review,{give_value:12610,get_value:12000,give_rap:11368,get_rap:12634,overpay_pct:.0508,avg_demand:2.333});
          state.itemBadgeMap={'101':['projected'],'202':[]};state.results=PricingState.visible(state.pricing.resultContributions);renderReview();
        }""")
        for width in (375,960,1440):
            self.page.set_viewport_size({'width':width,'height':900})
            card=self.page.locator('.review-cell').first
            positions=card.evaluate("""el=>({
              number:el.querySelector('[data-stat=value] dd>span').getBoundingClientRect().left,
              demand:el.querySelector('[data-stat=demand]').previousElementSibling.getBoundingClientRect().left
            })""")
            self.assertLess(abs(positions['number']-positions['demand']),1,positions)
            expect(card.locator('[data-loop-item="101"] [data-badge=projected]')).to_have_count(2)
            expect(card.locator('[data-loop-item="202"] [data-badge=projected],.review-cell-footer [data-badge]')).to_have_count(0)

    def test_maximum_item_counts_robux_and_large_values_fit_in_both_themes(self):
        self.generate_mixed()
        self.page.evaluate("""()=>{
          const custom={path:'custom',contributionId:'four-each',group_name:'Four for four',
            payload:{offer:{'101':2,'303':1,'404':1},require:{'202':4},offer_robux:999999999,require_robux:50000000}};
          state.pricing.resultContributions.push(custom);state.results=PricingState.visible(state.pricing.resultContributions);
          Object.assign(state.results[0].review,{give_value:1234567890123456,get_value:1234567890123457,give_rap:1234567890123455,get_rap:1234567890123456});
          renderReview();
        }""")
        for width in (375,640,960,1280,1600):
            for theme in ('dark','light'):
                self.page.set_viewport_size({'width':width,'height':1000})
                self.page.evaluate('theme=>document.documentElement.dataset.theme=theme',theme)
                geometry=self.page.locator('#reviewList .review-cell').evaluate_all("""cards=>cards.map(card=>{
                  const box=card.getBoundingClientRect(),stats=[...card.querySelectorAll('.review-stat dd')];
                  return {height:box.height,overflow:card.scrollWidth>card.clientWidth,
                    fit:[...card.querySelectorAll('[data-loop-item],.review-fact,.review-cell-flags')].every(el=>{
                      const b=el.getBoundingClientRect();return b.left>=box.left&&b.right<=box.right;
                    }),numbers:stats.every(stat=>stat.scrollWidth<=stat.clientWidth),font:parseFloat(getComputedStyle(stats[0]).fontSize)};
                })""")
                self.assertTrue(all(row['height']<=160 and not row['overflow'] and row['fit'] and row['numbers'] and row['font']>=12 for row in geometry),geometry)
                self.assertLess(max(row['height'] for row in geometry)-min(row['height'] for row in geometry),1)
        first=self.page.locator('#reviewList .review-cell').first
        self.assertIn('1,234,567,890,123,456',first.locator('[data-stat=value]').get_attribute('title'))
        self.assertIn('T',first.locator('[data-stat=value] dd').inner_text())
        maximum=self.page.locator('#reviewList .review-cell').last
        expect(maximum.locator('[data-loop-item]')).to_have_count(8)
        expect(maximum.locator('[data-stat=value]')).to_have_attribute('aria-label','Value: \u2014')

    def test_enter_edits_and_ctrl_d_opens_a_draft_only_on_the_card(self):
        self.generate()
        card = self.page.locator('#reviewList .review-cell').first
        modal = self.page.locator('#customModal')
        card.press('Enter')
        expect(modal).to_be_visible()
        expect(self.page.locator('#cSubmit')).to_have_text('Save changes')
        modal.get_by_role('button', name='Cancel', exact=True).click()
        card.locator('[data-review-name]').press('Control+d')
        expect(modal).to_be_hidden()
        card.press('Control+d')
        expect(modal).to_be_visible()
        expect(self.page.locator('#cSubmit')).to_have_text('Add trade')
        self.assertTrue(self.page.locator('#cName').input_value().endswith(' copy'))
        self.page.locator('#cSubmit').click()
        expect(self.page.locator('#cError')).to_contain_text('already in Review')
        self.assertEqual(self.page.evaluate('state.results.length'), 1)
        self.page.locator('#cRobux').fill('120')
        self.page.locator('#cSubmit').click()
        expect(modal).to_be_hidden()
        expect(self.page.locator('#reviewList .review-cell')).to_have_count(2)

    def test_menu_keyboard_edit_focus_and_cancel_preserve_the_original(self):
        self.generate_mixed()
        original=self.page.evaluate('JSON.stringify(state.pricing.resultContributions)')
        card=self.page.locator('#reviewList .review-cell').first;card.focus();card.press('Shift+F10')
        menu=self.page.get_by_role('menu',name='Review trade actions')
        expect(menu.get_by_role('menuitem',name='Edit',exact=True)).to_be_focused()
        self.page.keyboard.press('End');expect(menu.get_by_role('menuitem',name='Remove',exact=True)).to_be_focused()
        self.page.keyboard.press('Escape')
        expect(card.locator('[data-review-actions]')).to_be_focused()
        self.review_action(1,'Edit')
        self.page.locator('#cSubmit').focus();self.page.keyboard.press('Tab');expect(self.page.locator('#cName')).to_be_focused()
        self.page.keyboard.press('Shift+Tab');expect(self.page.locator('#cSubmit')).to_be_focused()
        self.page.locator('#cName').fill('Discard this')
        self.page.locator('#customModal').get_by_role('button',name='Cancel',exact=True).click()
        self.assertEqual(self.page.evaluate('JSON.stringify(state.pricing.resultContributions)'),original)
        name=card.locator('[data-review-name]');name.fill('')
        self.page.evaluate('renderReview()')
        expect(name).to_have_value('')

    def test_duplicate_is_a_draft_and_remove_undo_restores_all_provider_contributions(self):
        self.generate()
        self.page.evaluate("""()=>{const t=state.results[0];state.pricing.resultContributions.push({...t,contributionId:'same-other-provider',generation:{...t.generation,basis:'routility_value'}});
          state.results=PricingState.visible(state.pricing.resultContributions);renderReview();}""")
        self.review_action(1,'Duplicate')
        self.page.locator('#cSubmit').click();expect(self.page.locator('#cError')).to_contain_text('already in Review')
        self.assertEqual(self.page.evaluate('state.results.length'),1)
        self.page.locator('#cRobux').fill('120');self.page.locator('#cSubmit').click()
        expect(self.page.locator('#customModal')).to_be_hidden()
        self.assertEqual(self.page.evaluate('state.results.length'),2)
        self.review_action(1,'Remove')
        self.assertEqual(self.page.evaluate('state.pricing.resultContributions.length'),1)
        self.page.locator('#reviewNotice').get_by_role('button',name='Undo').click()
        expect(self.page.locator('#reviewList .review-cell')).to_have_count(2)
        self.assertEqual(self.page.evaluate('state.pricing.resultContributions.length'),3)
        self.assertEqual(self.page.evaluate('state.results[0].contributionId'),self.page.evaluate('state.pricing.resultContributions[0].contributionId'))

    def test_hover_source_switch_and_names_flags_images_survive_refresh(self):
        self.generate_mixed()
        card=self.page.locator('#reviewList .review-cell').first
        self.page.evaluate("state.pricingCatalog['101'].demand='high'")
        card.locator('[data-loop-item="101"]').first.hover()
        tip=self.page.locator('#reviewItemInfo');expect(tip).to_be_visible()
        self.assertTrue(tip.locator('[data-info=name]').evaluate('el=>el.scrollHeight<=el.clientHeight'))
        expect(tip.locator('[data-badge=ultra-rare]')).to_be_visible()
        self.page.locator('#reviewItemInfoSource').click()
        expect(tip.locator('[data-info=source]')).to_have_text('RoUtility')
        expect(tip.locator('[data-info=value]')).to_have_text('800')
        expect(tip.locator('[data-info=demand]')).to_have_text('High')
        self.page.wait_for_function("document.querySelector('#reviewItemInfoSource img').classList.contains('spin-source')")
        self.page.evaluate("window.keptReviewImages=[...document.querySelectorAll('#reviewList .queue-items img')];renderReview()")
        self.assertTrue(self.page.evaluate('keptReviewImages.every(image=>image.isConnected)'))
        # Switching the item-detail source never changes a recipe's generation comparisons.
        expect(card.locator('[data-stat=value]')).to_have_attribute('title','Value: 20,000 \u2192 21,000')

    def test_catalog_markup_is_text_and_next_keeps_every_recipe(self):
        self.generate_mixed()
        self.page.evaluate("""()=>{state.pricing.resultContributions[0].group_name='<img src=x onerror=window.cellInjected=true>';state.results=PricingState.visible(state.pricing.resultContributions);renderReview();}""")
        self.assertFalse(self.page.evaluate('Boolean(window.cellInjected)'))
        expect(self.page.locator('#reviewList .review-title').first).to_have_value('<img src=x onerror=window.cellInjected=true>')
        self.page.locator('#reviewSearch').fill('USD downgrade')
        expect(self.page.locator('#reviewList .review-cell')).to_have_count(1)
        self.page.evaluate('async()=>await queueAll()')
        self.assertEqual(len(self.queued),3)


if __name__=='__main__':unittest.main()
