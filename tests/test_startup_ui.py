"""Offline startup cover, recovery, and keyboard-focus checks."""
from copy import deepcopy
from io import BytesIO
from urllib.parse import urlsplit
from pathlib import Path
import unittest

from PIL import Image

from playwright.sync_api import sync_playwright
from tests.offline_badge_ui import app
from tests.test_startup_workspace import ENTRY


class StartupUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw=sync_playwright().start();cls.browser=cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close();cls.pw.stop()

    def setUp(self):
        self.page=self.browser.new_page(viewport={'width':1440,'height':900})
        self.page.set_default_timeout(5000)
        self.client=app.test_client();self.errors=[];self.calls=[];self.posts=[]
        self.page.on('pageerror',lambda error:self.errors.append(str(error)))
        self.saved={'schema_version':1,'id':'fixture','step':3,'send_view':'users','upgrade_basis':'routility_usd',
            'setup':{'version':6,'active_generation_basis':'routility_value','pricing_inputs':{
                'rolimons_value':{'selected':['101']},'routility_usd':{'overrides':{'202':'2.25'}}}},
            'results':[deepcopy(ENTRY)],'queue':[deepcopy(ENTRY)]}
        self.queue={'queue':[],'contributions':[],'revision':0}
        self.fail=False;self.active=False;self.delay=False
        def serve(route):
            url=urlsplit(route.request.url);method=route.request.method
            if url.hostname!='startup.test':route.abort();return
            if url.path.startswith('/api/workspace'):
                self.calls.append((url.path,method))
                if self.fail:route.fulfill(status=500,json={'error':'fixture failure'});return
                if url.path.endswith('/restore'):
                    self.queue={'queue':self.saved['queue'],'contributions':self.saved['queue'],'revision':7}
                    route.fulfill(json={'workspace':self.saved,'queue':self.queue});return
                if method=='POST':self.posts.append(route.request.post_data_json);route.fulfill(json={'ok':True});return
                if method=='DELETE':route.fulfill(json={'ok':True});return
                if self.delay:
                    # Keep the request pending until the test explicitly releases it.
                    self.waiting=route;return
                route.fulfill(json=self.response());return
            if url.path=='/api/queue':route.fulfill(json=self.queue);return
            if url.path in ('/api/send/start','/api/send/prepare'):raise AssertionError('Startup must never send or prepare')
            response=self.client.open(url.path+('?' +url.query if url.query else ''),method=method,
                data=route.request.post_data,content_type=route.request.headers.get('content-type'))
            route.fulfill(status=response.status_code,body=response.data,content_type=response.content_type);response.close()
        self.page.route('**/*',serve)

    def response(self):
        return {'workspace':self.saved,'summary':{'has_work':bool(self.saved),'review':1,'staged':1},'active':self.active,'queue':self.queue}

    def open(self):self.page.goto('http://startup.test/');self.page.wait_for_selector('[data-booting]',state='detached')

    def tearDown(self):
        self.page.close();self.assertEqual(self.errors,[])

    def test_restore_inputs_recipes_sources_and_id_counter_without_starting(self):
        self.open();dialog=self.page.get_by_role('dialog',name='Restore workspace?')
        self.assertTrue(dialog.is_visible())
        self.assertEqual(self.page.evaluate('document.activeElement.className'),'modal startup-dialog')
        self.assertEqual(dialog.evaluate('el=>getComputedStyle(el).boxShadow'),'none')
        dialog.get_by_role('button',name='Restore',exact=True).click()
        self.page.wait_for_function('state.results.length===1 && state.queue.length===1')
        self.assertEqual(self.page.evaluate('[state.comboBasis,state.upgradeBasis,contributionSeq]'),['routility_value','routility_usd',42])
        self.page.wait_for_function("state.inv.some(x=>x.asset_id==='101' && x.selected)")
        self.page.evaluate("state.pricing.resultContributions[0].group_name='Edited';Workspace.flush()")
        self.assertEqual(self.posts[-1]['results'][0]['payload'],ENTRY['payload'])

    def test_start_fresh_deletes_saved_workspace(self):
        self.open();self.page.get_by_role('button',name='Start fresh',exact=True).click()
        self.page.wait_for_function("!document.querySelector('.startup-dialog')")
        self.assertIn(('/api/workspace','DELETE'),self.calls)
        self.assertEqual(self.page.evaluate('state.results.length'),0)

    def test_escape_keeps_saved_copy_and_keyboard_focus_works(self):
        self.open();self.page.keyboard.press('Tab')
        self.assertEqual(self.page.evaluate('document.activeElement.textContent'),'Start fresh')
        self.page.keyboard.press('Shift+Tab')
        self.assertEqual(self.page.evaluate('document.activeElement.textContent'),'Restore')
        self.page.keyboard.press('Escape');self.page.evaluate('Workspace.flush()')
        self.assertNotIn(('/api/workspace','DELETE'),self.calls);self.assertEqual(self.posts,[])
        self.assertEqual(self.page.evaluate('document.documentElement.dataset.focusInput'),'keyboard')

    def test_first_run_and_failed_recovery_leave_app_usable(self):
        self.saved=None;self.open()
        self.assertEqual(self.page.locator('.startup-dialog').count(),0)
        self.fail=True;self.page.reload();self.page.wait_for_selector('[data-booting]',state='detached')
        self.assertTrue(self.page.get_by_role('button',name='Downgrade',exact=True).is_visible())

    def test_add_roblox_id_after_startup_polling_finishes(self):
        self.saved=None
        cfg=self.client.get('/api/config').get_json()
        cfg['app']['user_id']=None
        reads=[];writes=[];lookups=[]
        def config(route):
            if route.request.method=='POST':
                writes.append(route.request.post_data_json)
                if len(writes)==1:
                    route.fulfill(status=400,json={'error':'Fixture save failed'});return
                cfg['app'].update(writes[-1]['app'])
                route.fulfill(json={'ok':True});return
            reads.append(route.request.url)
            route.fulfill(json=cfg)
        self.page.route('**/api/config*',config)
        self.page.on('request',lambda r:lookups.append(r.url) if urlsplit(r.url).path=='/api/gate' else None)
        self.page.clock.install()
        self.open()
        button=self.page.get_by_role('button',name='Add Roblox ID')
        self.assertTrue(button.is_visible())
        button.press('Enter')
        field=self.page.get_by_label('Roblox ID',exact=True)
        field.wait_for()
        self.assertTrue(field.evaluate('el=>el===document.activeElement'))
        self.page.keyboard.press('Escape')
        self.assertTrue(button.evaluate('el=>el===document.activeElement'))
        self.page.set_viewport_size({'width':390,'height':760})
        self.page.get_by_role('button',name='Upgrade',exact=True).click()
        self.assertTrue(button.evaluate('el=>el.getBoundingClientRect().right<=innerWidth'))
        for _ in range(21):self.page.clock.fast_forward(1000)
        count=len(reads)
        self.page.clock.fast_forward(2000)
        self.assertEqual(len(reads),count)
        button.click()
        field.fill('abc')
        self.assertGreater(field.bounding_box()['width'],140)
        save=self.page.get_by_role('button',name='Save changes',exact=True)
        save.click()
        self.assertEqual(writes,[])
        field.fill('78')
        save.click()
        self.page.get_by_text('Fixture save failed',exact=True).wait_for()
        self.assertIsNone(self.page.evaluate('state.userId'))
        save.click()
        self.page.get_by_text('Saved.',exact=True).wait_for()
        self.assertEqual(self.page.evaluate('state.userId'),78)
        field.fill('77')
        save.click()
        self.page.wait_for_function('state.userId===77')
        self.assertEqual(writes[-1]['app']['user_id'],77)
        self.page.locator('#settingsOverlay').get_by_role('button',name='Close',exact=True).click()
        self.assertEqual(lookups,[])
        self.page.get_by_role('button',name='Refresh',exact=True).click()
        self.page.locator('#invBody [data-ccid]').first.wait_for()
        self.page.get_by_role('button',name='Downgrade',exact=True).click()
        self.page.locator('#downCards .card').first.wait_for()
        self.assertEqual(lookups,['http://startup.test/api/gate?user_id=77'])
        self.page.evaluate('openSettings("inventory")')
        field.fill('79')
        save.click()
        self.page.get_by_text('Saved.',exact=True).wait_for()
        self.assertEqual(self.page.evaluate('state.userId'),77)

    def test_live_queue_reload_does_not_offer_restore(self):
        self.queue={'queue':[ENTRY],'contributions':[ENTRY],'revision':9};self.active=True
        self.open()
        self.assertEqual(self.page.locator('.startup-dialog').count(),0)
        self.assertEqual(self.page.evaluate('state.queueRevision'),9)
        self.assertEqual(self.page.locator('.view.active').get_attribute('id'),'v4')

    def test_cover_and_prompt_fit_both_themes_and_mobile(self):
        self.delay=True;self.page.goto('http://startup.test/',wait_until='domcontentloaded')
        self.page.wait_for_function("document.querySelector('#startupCover') && getComputedStyle(document.querySelector('#startupCover')).display==='flex'")
        output=Path('build/startup-review');output.mkdir(parents=True,exist_ok=True)
        self.page.screenshot(path=str(output/'loading.png'))
        self.waiting.fulfill(json=self.response());self.page.wait_for_selector('.startup-dialog')
        self.page.evaluate("Promise.all(document.querySelector('.startup-back').getAnimations({subtree:true}).map(a=>a.finished))")
        for width,theme in [(1440,'dark'),(390,'dark'),(390,'light'),(1440,'light')]:
            self.page.set_viewport_size({'width':width,'height':900 if width>400 else 760})
            self.page.evaluate('theme=>document.documentElement.dataset.theme=theme',theme)
            rect=self.page.locator('.startup-dialog').bounding_box()
            self.assertGreaterEqual(rect['x'],0);self.assertLessEqual(rect['x']+rect['width'],width)
            self.page.screenshot(path=str(output/f'restore-{width}-{theme}.png'))

    def test_restore_background_matches_loading_in_both_themes(self):
        self.open()
        dialog=self.page.get_by_role('dialog',name='Restore workspace?')
        self.assertTrue(dialog.is_visible())
        for theme in ('dark','light'):
            with self.subTest(theme=theme):
                self.page.evaluate("""theme=>{
                  document.documentElement.dataset.theme=theme;
                  document.documentElement.dataset.booting="";
                }""",theme)
                self.page.locator('#startupCover').wait_for(state='visible')
                loading=Image.open(BytesIO(self.page.screenshot())).convert('RGB').getpixel((10,300))
                self.page.evaluate("delete document.documentElement.dataset.booting")
                self.assertTrue(dialog.is_visible())
                for _ in range(3):
                    prompt=Image.open(BytesIO(self.page.screenshot())).convert('RGB').getpixel((10,300))
                    self.assertEqual(prompt,loading)

    def test_restore_dialog_and_list_use_the_same_surfaces_as_market(self):
        self.open()
        dialog=self.page.get_by_role('dialog',name='Restore workspace?')
        for theme in ('dark','light'):
            with self.subTest(theme=theme):
                self.page.evaluate("theme=>document.documentElement.dataset.theme=theme",theme)
                surfaces=dialog.evaluate("""el=>({
                    dialog:getComputedStyle(el).backgroundColor,
                    list:getComputedStyle(el.querySelector('.startup-summary')).backgroundColor,
                    panel:getComputedStyle(document.documentElement).getPropertyValue('--panel').trim(),
                    card:getComputedStyle(document.documentElement).getPropertyValue('--card').trim(),
                    animation:getComputedStyle(el).animationName
                })""")
                expected={'dark':('rgb(36, 36, 38)','rgb(42, 42, 45)'),
                          'light':('rgb(255, 255, 255)','rgb(255, 255, 255)')}[theme]
                self.assertEqual((surfaces['dialog'],surfaces['list']),expected)
                self.assertEqual(surfaces['animation'],'none')
