"""Exercise the real preferences UI with browser APIs stubbed; no session reads."""
from pathlib import Path
import unittest

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
INIT = r"""
(() => {
  const state = {data:{}, grants:[], requests:[], removed:[], messages:[], allow:true};
  window.fixture=state;
  const listeners=[];
  window.chrome={
    storage:{local:{
      get:async()=>structuredClone(state.data),
      set:async value=>{
        const changes=Object.fromEntries(Object.entries(structuredClone(value)).map(([key,newValue])=>[key,{newValue}]));
        Object.assign(state.data,structuredClone(value));
        for(const fn of listeners) fn(changes,'local');
      },
    },onChanged:{addListener(fn){listeners.push(fn);}}},
    permissions:{
      request:async({origins})=>{state.requests.push([...origins]);if(!state.allow)return false;state.grants=[...new Set([...state.grants,...origins])];return true;},
      remove:async({origins})=>{state.removed.push([...origins]);state.grants=state.grants.filter(value=>!origins.includes(value));return true;},
    },
    cookies:{get(){throw Error('The UI must not read cookies');},getAll(){throw Error('The UI must not read cookies');}},
    runtime:{sendMessage:async message=>{
      state.messages.push(message);
      if(message.action==='settingsChanged') return {ok:true};
      const result={ok:true,detail:'Synced selected services.',revision:state.data.syncSettings.revision,time:'2026-12-14T00:00:00Z'};
      state.data.lastSync=result;return result;
    }},
  };
})();
"""


class CredentialSyncSetupUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.page = self.browser.new_page(viewport={'width': 410, 'height': 1000})
        self.page.add_init_script(INIT)
        self.page.goto((ROOT / 'extension/popup.html').as_uri())
        self.page.wait_for_function("!document.getElementById('status').textContent.includes('Loading')")

    def tearDown(self):
        self.page.close()

    def save(self):
        self.page.get_by_role('button', name='Save preferences').click()
        self.page.wait_for_function("!document.getElementById('save').disabled")

    def test_defaults_are_off_and_opening_setup_requests_no_access(self):
        self.assertEqual(self.page.locator('input:checked').count(), 0)
        self.assertTrue(self.page.get_by_role('button', name='Sync now').is_disabled())
        self.assertEqual(self.page.evaluate('fixture.requests.length + fixture.messages.length'), 0)
        self.assertIn('Sync is off', self.page.locator('#status').inner_text())
        self.assertFalse(self.page.evaluate('document.documentElement.scrollWidth > innerWidth'))
        self.page.set_viewport_size({'width': 360, 'height': 520})
        self.assertFalse(self.page.evaluate('document.documentElement.scrollWidth > innerWidth'))

    def test_save_requests_only_selected_site_without_syncing(self):
        self.page.locator('#rolimons').check()
        self.save()
        self.assertEqual(self.page.evaluate('fixture.requests'), [['https://*.rolimons.com/*']])
        self.assertEqual(self.page.evaluate('fixture.data.syncSettings.services.rolimons'), True)
        self.assertEqual(self.page.evaluate('fixture.data.syncSettings.services.roblox'), False)
        self.assertEqual(self.page.evaluate('fixture.data.syncSettings.automatic'), False)
        self.assertEqual(self.page.evaluate("fixture.messages.filter(row=>row.action==='syncNow').length"), 0)
        self.assertFalse(self.page.get_by_role('button', name='Sync now').is_disabled())

    def test_denied_permission_keeps_saved_preferences_unchanged(self):
        self.page.locator('#routility').check()
        self.save()
        before = self.page.evaluate('fixture.data.syncSettings')
        self.page.evaluate('fixture.allow=false')
        self.page.locator('#roblox').check()
        self.save()
        self.assertEqual(self.page.evaluate('fixture.data.syncSettings'), before)
        self.assertIn('not granted', self.page.locator('#status').inner_text())
        self.assertTrue(self.page.get_by_role('button', name='Sync now').is_disabled())

    def test_disabling_removes_site_access_and_keeps_manual_sync_disabled(self):
        self.page.locator('#adurite').check()
        self.page.locator('#automatic').check()
        self.save()
        self.page.locator('#adurite').uncheck()
        self.save()
        self.assertEqual(self.page.evaluate('fixture.grants'), [])
        self.assertFalse(self.page.evaluate('fixture.data.syncSettings.automatic'))
        self.assertTrue(self.page.get_by_role('button', name='Sync now').is_disabled())
        self.assertIn('Sync is off', self.page.locator('#status').inner_text())

    def test_saved_choices_reload_and_manual_sync_has_explicit_action(self):
        self.page.locator('#roblox').check()
        self.save()
        state = self.page.evaluate('fixture.data')
        self.page.add_init_script('fixture.data=' + __import__('json').dumps(state))
        self.page.reload()
        self.page.wait_for_function("!document.getElementById('status').textContent.includes('Loading')")
        self.assertTrue(self.page.locator('#roblox').is_checked())
        self.page.get_by_role('button', name='Sync now').click()
        self.page.wait_for_function("document.getElementById('status').textContent.includes('Synced selected')")
        self.assertEqual(self.page.evaluate("fixture.messages.filter(row=>row.action==='syncNow').length"), 1)
        self.assertNotIn('cookie', self.page.evaluate('JSON.stringify(fixture.data)').lower())
