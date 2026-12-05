"""Offline staged-recipe cards, revisions, grouped sources, and editor coverage."""
from copy import deepcopy
import unittest

from playwright.sync_api import expect
from core.trade_recipes import visible_entries, recipe_key
from tests import test_compact_review as fixture


SAMPLES = [
    dict(path='upgrade',group_name='Upgrade pair',contributionId='up-r',scope='upgrade:rolimons_value',
         payload=dict(give_ids=[101,101],get_id=202,robux_added=100),generation=dict(basis='rolimons_value',unit='value'),
         review=dict(give_names=['Crown','Crown'],get_name='Rare crown',give_value=2400,get_value=2600,
                     give_rap=2000,get_rap=2300,overpay_pct=.08,avg_demand=3)),
    dict(path='upgrade',group_name='RoUtility pair',contributionId='up-u',scope='upgrade:routility_value',
         payload=dict(give_ids=[101,101],get_id=202,robux_added=100),generation=dict(basis='routility_value',unit='value')),
    dict(path='downgrade',group_name='Smaller items',contributionId='down',
         payload=dict(anchor_asset_id=202,item_ids=[101,303]),generation=dict(basis='routility_value',unit='value'),
         review=dict(base_name='Rare crown',item_names=['Crown','Bundle'],anchor_value=2400,total_value=2700,
                     give_rap=2000,get_rap=2100,overpay_pct=.125,avg_demand=2)),
    dict(path='custom',group_name='Custom trade',contributionId='custom',
         payload=dict(offer={'404':1},require={'303':1},offer_robux=50,require_robux=25)),
    dict(path='custom',group_name='Four for one',contributionId='four',
         payload=dict(offer={'101':2,'303':1,'404':1},require={'202':1},offer_robux=100,require_robux=0)),
    dict(path='upgrade',group_name='USD upgrade',contributionId='usd',
         payload=dict(give_ids=[303],get_id=404,robux_added=0),generation=dict(basis='routility_usd',unit='usd'),
         review=dict(give_names=['Bundle'],get_name='Hat',give_value='1.25',get_value='1.50',
                     give_rap=1000,get_rap=1200,overpay_pct=.2,avg_demand=2)),
]


class QueueCardTests(unittest.TestCase):
    setUpClass=classmethod(fixture.CompactReviewTests.setUpClass.__func__)
    tearDownClass=classmethod(fixture.CompactReviewTests.tearDownClass.__func__)
    tearDown=fixture.CompactReviewTests.tearDown

    def setUp(self):
        fixture.CompactReviewTests.setUp(self)
        self.page.wait_for_load_state('networkidle')
        self.store=deepcopy(SAMPLES);self.revision=11;self.posts=[];self.running=False;self.fail=False

        def queue(route):
            if route.request.method=='POST':
                body=route.request.post_data_json;self.posts.append(body)
                if self.fail:
                    route.fulfill(status=503,json={'error':'fixture save failure'});return
                if body['revision']!=self.revision:
                    route.fulfill(status=409,json={'error':'queue changed'});return
                self.store=deepcopy(body['contributions']);self.revision+=1
            route.fulfill(json={'queue':visible_entries(self.store),'contributions':self.store,'revision':self.revision})

        self.page.route('**/api/queue',queue)
        self.page.route('**/api/send/status',lambda route:route.fulfill(json={'running':self.running,'trades_sent':0}))
        self.page.evaluate('show(4)')
        expect(self.page.locator('#queueList .loop-row')).to_have_count(5)
        self.menu=self.page.get_by_role('menu',name='Queued trade actions')

    def action(self,index,label):
        self.page.get_by_role('button',name=f'Actions for queued trade {index}',exact=True).click()
        self.menu.get_by_role('menuitem',name=label,exact=True).click()

    def drag_after(self,index,target,release=True):
        row=self.page.locator('#queueList .loop-row').nth(index)
        row.scroll_into_view_if_needed()
        box=row.locator('.loop-grip').bounding_box()
        self.page.mouse.move(box['x']+box['width']/2,box['y']+box['height']/2)
        self.page.mouse.down();self.page.mouse.move(box['x']+box['width']/2+7,box['y']+box['height']/2)
        expect(self.page.locator('.loop-drag-ghost')).to_have_count(1)
        rows=self.page.locator('#queueList .loop-row');box=rows.nth(target).bounding_box()
        grid=rows.nth(0).bounding_box()['y']==rows.nth(1).bounding_box()['y']
        self.page.mouse.move(box['x']+box['width']-4 if grid else box['x']+box['width']/2,
                             box['y']+box['height']/2 if grid else box['y']+box['height']-4,steps=5)
        if release:self.page.mouse.up()

    def test_queue_and_progress_are_separate_and_columns_adapt(self):
        expect(self.page.locator('#queuePane')).to_be_visible()
        expect(self.page.locator('#cardsView')).to_be_hidden()
        for width,columns in ((1600,5),(1200,4),(960,3),(390,1)):
            with self.subTest(width=width):
                self.page.set_viewport_size({'width':width,'height':960})
                tracks=self.page.locator('#queueList').evaluate("el=>getComputedStyle(el).gridTemplateColumns.split(' ').length")
                self.assertEqual(tracks,columns)
                self.assertTrue(self.page.locator('#queueList .loop-row').evaluate_all("""rows=>rows.every(row=>{
                  const box=row.getBoundingClientRect();return row.scrollWidth<=row.clientWidth&&
                    [...row.querySelectorAll('[data-loop-item]')].every(el=>{
                      const rect=el.getBoundingClientRect();return rect.left>=box.left&&rect.right<=box.right;
                    });
                })"""))
        self.page.get_by_role('button',name='Progress',exact=True).click()
        expect(self.page.locator('#queuePane')).to_be_hidden()
        expect(self.page.locator('#cardsView')).to_be_visible()
        self.assertEqual(len(self.store),6)

    def test_drag_commits_on_release_and_moves_all_provider_contributions(self):
        before=deepcopy(self.store)
        self.drag_after(0,2,release=False)
        self.assertEqual(self.store,before);self.assertEqual(self.posts,[])
        self.page.mouse.up()
        expect(self.page.locator('#queueList .queue-name').nth(2)).to_have_text('Upgrade pair')
        self.assertEqual([entry['contributionId'] for entry in self.store],['down','custom','up-r','up-u','four','usd'])
        self.assertEqual(self.store[2:4],before[:2])

    def test_small_mouse_drift_escape_and_keyboard_reorder(self):
        row=self.page.locator('#queueList .loop-row').first
        box=row.locator('.loop-grip').bounding_box()
        self.page.mouse.move(box['x']+10,box['y']+10);self.page.mouse.down()
        self.page.mouse.move(box['x']+13,box['y']+12)
        expect(self.page.locator('.loop-drag-ghost')).to_have_count(0)
        self.page.mouse.up();self.assertEqual(self.posts,[])
        self.drag_after(0,2,release=False)
        self.page.keyboard.press('Escape');self.page.mouse.up()
        self.assertEqual(self.posts,[])
        row.focus();row.press('Alt+ArrowDown')
        expect(self.page.locator('#queueList .queue-name').first).to_have_text('Smaller items')
        row=self.page.locator('#queueList .loop-row').nth(1)
        row.press('Control+d')
        expect(self.page.locator('#cSubmit')).to_have_text('Add copy')
        self.assertEqual(len(self.posts),1)
        self.page.locator('#customModal').get_by_role('button',name='Cancel',exact=True).click()

    def test_robux_is_centered_and_collapsed_cards_have_consistent_heights(self):
        self.page.evaluate("""state.queue.push({path:'custom',group_name:'Four for four',
          payload:{offer:{'101':2,'303':1,'404':1},require:{'202':4},offer_robux:999999,require_robux:999999}});
          TradeQueue.render(true)""")
        for width in (1600,1280,960):
            with self.subTest(width=width):
                self.page.set_viewport_size({'width':width,'height':960})
                geometry=self.page.locator('#queueList .loop-row').evaluate_all("""rows=>rows.map(row=>({
                  height:row.getBoundingClientRect().height,
                  offsets:[...row.querySelectorAll('.queue-side')].flatMap(side=>{
                    const money=side.querySelector('.queue-money>span');if(!money)return [];
                    const items=[...side.querySelectorAll('[data-loop-item]')],first=items[0].getBoundingClientRect(),last=items.at(-1).getBoundingClientRect(),m=money.getBoundingClientRect();
                    return [Math.abs((first.left+last.right-m.left-m.right)/2)];
                  })
                }))""")
                self.assertLess(max(row['height'] for row in geometry)-min(row['height'] for row in geometry),1)
                self.assertLessEqual(max(row['height'] for row in geometry),110)
                self.assertTrue(all(offset<.6 for row in geometry for offset in row['offsets']))
                self.assertTrue(self.page.locator('#queueList .loop-row').evaluate_all(
                    'rows=>rows.every(row=>row.scrollWidth<=row.clientWidth)'))

    def test_editor_focus_stays_in_the_popup_and_external_run_locks_save(self):
        self.action(1,'Edit')
        self.page.locator('#cSubmit').focus();self.page.keyboard.press('Tab')
        expect(self.page.locator('#cName')).to_be_focused()
        self.page.keyboard.press('Shift+Tab')
        expect(self.page.locator('#cSubmit')).to_be_focused()
        self.running=True;self.page.evaluate('sendRunning=true;renderQueue()')
        expect(self.page.locator('#cSubmit')).to_be_disabled()
        expect(self.page.locator('#cError')).to_contain_text('Stop sending')
        self.assertEqual(self.posts,[])
        self.page.locator('#customModal').get_by_role('button',name='Cancel',exact=True).click()
        self.assertEqual(self.store,SAMPLES)

    def test_edit_replaces_the_recipe_in_place_without_touching_review(self):
        self.action(1,'Edit')
        expect(self.page.locator('#customModal')).to_be_visible()
        self.assertTrue(self.page.locator('#customModal .slot-art .item-badge img').evaluate_all(
            'icons=>icons.every(icon=>icon.getBoundingClientRect().width<=18)'))
        self.assertEqual(self.store,SAMPLES)
        self.page.locator('#cName').fill('Edited queued trade')
        self.page.locator('#cRobux').fill('120')
        self.page.locator('#cSubmit').click()
        expect(self.page.locator('#customModal')).to_be_hidden()
        self.assertEqual(self.store[0]['group_name'],'Edited queued trade')
        self.assertEqual(self.store[0]['payload']['offer_robux'],120)
        self.assertEqual(self.store[0]['path'],'custom')
        self.assertEqual(len(self.store),5)
        self.assertEqual(self.page.evaluate('state.pricing.resultContributions'),[])
        self.assertEqual(self.store[1:],SAMPLES[2:])

    def test_duplicate_is_an_editable_copy_and_identical_recipes_stay_deduplicated(self):
        self.action(1,'Duplicate')
        expect(self.page.locator('#customModal')).to_be_visible()
        expect(self.page.locator('#cSubmit')).to_have_text('Add copy')
        self.page.locator('#cSubmit').click()
        expect(self.page.locator('#cError')).to_contain_text('already queued')
        self.assertEqual(self.posts,[])
        self.page.locator('#cRobux').fill('130')
        self.page.locator('#cSubmit').click()
        expect(self.page.locator('#customModal')).to_be_hidden()
        self.assertEqual(len(visible_entries(self.store)),6)
        self.assertEqual(self.store[:2],SAMPLES[:2])
        self.assertEqual(self.store[2]['payload']['offer_robux'],130)

    def test_cancel_and_remove_with_undo_preserve_the_original_recipe(self):
        self.action(1,'Edit')
        self.page.locator('#cName').fill('Discard me')
        self.page.locator('#customModal').get_by_role('button',name='Cancel',exact=True).click()
        self.assertEqual(self.store,SAMPLES)
        self.action(1,'Remove')
        expect(self.page.locator('#queueList .loop-row')).to_have_count(4)
        self.assertEqual(self.store,SAMPLES[2:])
        self.page.get_by_role('button',name='Undo',exact=True).click()
        expect(self.page.locator('#queueList .loop-row')).to_have_count(5)
        self.assertEqual(self.store,SAMPLES)

    def test_stale_edit_cannot_overwrite_an_external_queue_update(self):
        self.action(1,'Edit')
        self.store[2]['group_name']='External rename';self.revision+=1
        self.page.locator('#cRobux').fill('120')
        self.page.locator('#cSubmit').click()
        expect(self.page.locator('#cError')).to_contain_text('Could not save')
        self.assertEqual(self.store[2]['group_name'],'External rename')
        self.assertEqual(self.store[0],SAMPLES[0])
        self.assertEqual(self.page.evaluate('state.queueRevision'),12)
        self.assertEqual(len(self.posts),1)
        self.page.locator('#cSubmit').click()
        expect(self.page.locator('#cError')).to_contain_text('queue changed')
        self.assertEqual(len(self.posts),1)

    def test_failed_reorder_keeps_the_previous_order(self):
        self.fail=True
        self.drag_after(0,2)
        expect(self.page.locator('#toast')).to_contain_text('fixture save failure')
        self.assertEqual(self.store,SAMPLES)
        expect(self.page.locator('#queueList .queue-name').first).to_have_text('Upgrade pair')

    def test_active_run_locks_mutations(self):
        self.running=True
        self.page.evaluate('sendRunning=true;renderQueue()')
        expect(self.page.locator('#queuedLock')).to_be_visible()
        self.page.get_by_role('button',name='Actions for queued trade 1',exact=True).click()
        self.assertEqual(self.menu.locator('button:disabled').count(),3)
        self.page.keyboard.press('Escape')
        row=self.page.locator('#queueList .loop-row').first
        row.press('Alt+ArrowDown')
        box=row.locator('.loop-grip').bounding_box()
        self.page.mouse.move(box['x']+10,box['y']+10);self.page.mouse.down()
        self.page.mouse.move(box['x']+25,box['y']+20)
        expect(self.page.locator('.loop-drag-ghost')).to_have_count(0)
        self.page.mouse.up()
        self.assertEqual(self.posts,[])

    def test_details_and_item_hover_keep_source_metadata_and_existing_images(self):
        card=self.page.get_by_role('listitem',name='Queued trade 1',exact=True)
        card.locator('summary').click()
        expect(card.locator('details')).to_have_attribute('open','')
        self.assertIn('2,400',card.locator('dl').inner_text())
        usd=self.page.get_by_role('listitem',name='Queued trade 5',exact=True)
        usd.locator('summary').click()
        self.assertIn('$1.25',usd.locator('dl').inner_text())
        self.page.evaluate("window.queueImages=[...document.querySelectorAll('#queueList .queue-items img')];renderQueue();TradeQueue.render(true)")
        self.assertTrue(self.page.evaluate("queueImages.every(el=>el.isConnected)"))
        self.page.evaluate("state.pricingCatalog['101'].demand='high'")
        card.locator('[data-loop-item="101"]').first.hover()
        tip=self.page.locator('#queueItemInfo');expect(tip).to_be_visible()
        expect(tip.locator('[data-info=badges] [data-badge="ultra-rare"]')).to_be_visible()
        self.assertTrue(tip.locator('.item-badge img').evaluate_all('icons=>icons.every(icon=>icon.getBoundingClientRect().width<=15)'))
        self.page.locator('#queueItemSource').click()
        expect(tip.locator('[data-info=source]')).to_have_text('RoUtility')
        expect(tip.locator('[data-info=value]')).to_have_text('800')
        expect(tip.locator('[data-info=demand]')).to_have_text('High')

    def test_menu_keyboard_support_and_catalog_text_is_escaped(self):
        self.page.evaluate("state.queue[0].group_name='<img src=x onerror=window.queueInjected=true>';TradeQueue.render(true)")
        self.assertFalse(self.page.evaluate('Boolean(window.queueInjected)'))
        expect(self.page.locator('#queueList .queue-name').first).to_have_text('<img src=x onerror=window.queueInjected=true>')
        row=self.page.get_by_role('listitem',name='Queued trade 1',exact=True)
        row.focus();row.press('Shift+F10')
        expect(self.menu.get_by_role('menuitem',name='Edit',exact=True)).to_be_focused()
        self.page.keyboard.press('ArrowDown')
        expect(self.menu.get_by_role('menuitem',name='Duplicate',exact=True)).to_be_focused()
        self.page.keyboard.press('Escape')
        expect(row).to_be_focused()

    def large_queue(self,count=2000):
        self.store=[dict(path='custom',group_name=f'Trade batch {index+1}',contributionId=f'bulk-{index}',
                         payload=dict(offer={'101':1},require={'202':1},offer_robux=index+1,require_robux=0))
                    for index in range(count)]
        self.page.evaluate('refreshQueue()')
        expect(self.page.locator('#queueList .loop-row')).to_have_count(min(60,count))

    def test_thousands_are_paged_and_search_covers_the_whole_queue(self):
        self.large_queue()
        expect(self.page.locator('#queuedCount')).to_have_text('2,000')
        expect(self.page.locator('#queueRange')).to_have_text('1\u201360 of 2,000')
        self.page.get_by_role('button',name='Next queue page',exact=True).click()
        expect(self.page.locator('#queueList .loop-position').first).to_have_text('61')
        expect(self.page.locator('#queueList .loop-row')).to_have_count(60)
        search=self.page.locator('#queueSearch')
        search.fill('batch 2000')
        expect(self.page.locator('#queueList .loop-row')).to_have_count(1)
        expect(self.page.locator('#queueList .loop-position')).to_have_text('2000')
        expect(self.page.locator('#queueNext')).to_be_disabled()
        search.fill('  FX   BATCH  ')
        expect(self.page.locator('#queuedCount')).to_have_text('2,000 / 2,000')
        expect(self.page.locator('#queueList .loop-row')).to_have_count(60)
        search.fill('<img src=x onerror=window.searchInjected=true>')
        expect(self.page.locator('#queueList .loop-row')).to_have_count(0)
        self.assertFalse(self.page.evaluate('Boolean(window.searchInjected)'))
        search.fill('')
        expect(self.page.locator('#queueRange')).to_have_text('1\u201360 of 2,000')
        self.assertEqual(self.posts,[])

    def test_off_page_item_names_and_both_acronyms_are_indexed_without_thumbnails(self):
        lookups=[]
        def lookup(route):
            body=route.request.post_data_json;lookups.append(body)
            route.fulfill(json={'rows':[{'id':999991,'name':'Hidden Azure Crown','acronym':'HAC',
                                        'search_aliases':['rty'],'image_url':''}]})
        self.page.route('**/api/catalog/lookup',lookup)
        self.large_queue(121)
        self.store[-1]['payload']['require']={'999991':1}
        self.page.evaluate('refreshQueue()')
        for query in ['azure','HAC','RTY','999991']:
            with self.subTest(query=query):
                self.page.locator('#queueSearch').fill(query)
                expect(self.page.locator('#queueList .loop-row')).to_have_count(1)
                expect(self.page.locator('#queueList .loop-position')).to_have_text('121')
        self.assertTrue(any(999991 in body['ids'] or '999991' in body['ids']
                            for body in lookups if body.get('include_images') is False))
        self.assertTrue(all(len(body['ids'])<=100 for body in lookups))

    def test_large_queue_reorder_preserves_all_recipes(self):
        self.large_queue()
        row=self.page.locator('#queueList .loop-row').first
        row.focus();row.press('Alt+ArrowDown')
        expect(self.page.locator('#queueList .queue-name').first).to_have_text('Trade batch 2')
        expect(self.page.locator('#queueList .queue-name').nth(1)).to_have_text('Trade batch 1')
        self.assertEqual(len(self.store),2000)
        self.assertEqual(self.store[-1]['contributionId'],'bulk-1999')

    def test_page_end_drop_stays_on_that_page_and_search_edit_keeps_global_position(self):
        self.large_queue(125)
        self.page.set_viewport_size({'width':1600,'height':1900})
        self.drag_after(0,59)
        expect(self.page.locator('#queueList .queue-name').nth(59)).to_have_text('Trade batch 1')
        self.assertEqual(self.store[59]['contributionId'],'bulk-0')
        self.assertEqual(self.store[60]['contributionId'],'bulk-60')
        self.page.locator('#queueSearch').fill('batch 125')
        row=self.page.locator('#queueList .loop-row');row.focus();row.press('Alt+ArrowUp')
        self.assertEqual(len(self.posts),1)
        self.action(125,'Edit')
        self.page.locator('#cName').fill('Renamed last trade')
        self.page.locator('#cSubmit').click()
        expect(self.page.locator('#customModal')).to_be_hidden()
        self.assertEqual(self.store[-1]['group_name'],'Renamed last trade')
        self.assertEqual(self.store[-1]['payload']['offer_robux'],125)
        self.page.locator('#queueSearch').fill('')
        self.page.get_by_role('button',name='Next queue page',exact=True).click()
        self.page.get_by_role('button',name='Next queue page',exact=True).click()
        expect(self.page.locator('#queueList .loop-row')).to_have_count(5)
        expect(self.page.locator('#queueNext')).to_be_disabled()


if __name__=='__main__':unittest.main()
