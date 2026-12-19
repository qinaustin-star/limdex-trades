"""The update UI talks only to a synthetic desktop bridge."""
import unittest

from playwright.sync_api import expect

from tests import test_startup_ui as fixture


class UpdateUiTests(unittest.TestCase):
    setUpClass = classmethod(fixture.StartupUITests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.StartupUITests.tearDownClass.__func__)

    response = fixture.StartupUITests.response

    def setUp(self):
        fixture.StartupUITests.setUp(self)
        self.saved = None
        fixture.StartupUITests.open(self)
        self.page.emulate_media(reduced_motion="reduce")
        self.arrow = self.page.locator("#updateArrow")
        self.dialog = self.page.locator("#updateDialog")
        self.check = self.page.locator("#updateCheck")
        self.action = self.page.locator("#updateAction")

    def tearDown(self):
        fixture.StartupUITests.tearDown(self)

    def bridge(self, state="available"):
        self.page.evaluate("""state => {
          window.commands = [];
          window.release = {state, current: '0.2.0',
            version: ['available', 'manual'].includes(state) ? '0.2.1' : '',
            notes: '<img src=x onerror=alert(1)>\\nFix title bar controls.'};
          window.pywebview = {api: {
            get_update: async () => ({...release}),
            check_update: async () => {
              commands.push('check');
              return release = {...release, state:'error', error:'Try again later.'};
            },
            start_update: async () => {
              commands.push('build');
              return release = {...release, state:'building', error:''};
            },
            restart_update: async () => {
              commands.push('restart');
              return release = {...release, state:'ready', error:'Stop active tasks before restarting.'};
            },
            minimize: () => commands.push('minimize'),
            hide_to_tray: () => commands.push('tray')
          }};
          dispatchEvent(new Event('pywebviewready'));
        }""", state)

    def test_manual_update_shows_notes_only(self):
        self.bridge("manual")
        self.arrow.click()
        expect(self.page.locator("#updateMessage")).to_contain_text("signed Windows package")
        expect(self.page.locator("#updateNotes")).to_contain_text("Fix title bar controls.")
        expect(self.action).to_be_hidden()
        self.action.evaluate("button => button.click()")
        self.assertEqual(self.page.evaluate("commands"), [])
        self.page.keyboard.press("Escape")
        expect(self.dialog).to_be_hidden()

    def test_no_bridge_idle_and_manual_check_recovery(self):
        expect(self.arrow).to_be_hidden()
        self.page.evaluate("openSettings()")
        expect(self.page.locator("#settingsOverlay")).to_be_visible()
        expect(self.check).to_be_hidden()
        self.bridge("idle")
        expect(self.check).to_be_hidden()
        self.bridge("current")
        expect(self.arrow).to_be_hidden()
        self.check.click()
        expect(self.dialog).to_contain_text("Try again later.")
        expect(self.arrow).to_be_hidden()
        self.page.evaluate("""() => {
            pywebview.api.check_update = async () => {
              commands.push('retry');
              return release = {...release,state:'current',error:''};
            };
        }""")
        self.action.click()
        expect(self.dialog).to_contain_text("Up to date")
        expect(self.action).to_be_hidden()
        self.page.keyboard.press("Escape")
        expect(self.dialog).to_be_hidden()
        expect(self.check).to_be_focused()
        self.assertEqual(self.page.evaluate("commands"), ["check", "retry"])

    def test_notes_are_plain_text_and_restart_needs_confirmation(self):
        self.bridge()
        self.arrow.click()
        expect(self.dialog).to_have_accessible_name("Update available")
        expect(self.dialog).to_contain_text("Requires Git and Python 3.12.")
        expect(self.dialog).to_contain_text("0.2.0 → 0.2.1")
        expect(self.dialog).to_contain_text("<img src=x onerror=alert(1)>")
        expect(self.dialog.locator("img")).to_have_count(0)
        self.page.keyboard.press("Escape")
        expect(self.arrow).to_be_focused()
        self.assertEqual(self.page.evaluate("commands"), [])
        self.arrow.press("Enter")
        expect(self.action).to_have_text("Build update")
        self.action.click()
        expect(self.dialog).to_contain_text("Building update")
        expect(self.action).to_be_hidden()
        self.page.locator("#updateDismiss").click()
        self.page.evaluate("release.state='ready'; dispatchEvent(new Event('focus'))")
        expect(self.arrow).to_have_accessible_name("Update ready")
        expect(self.dialog).to_be_hidden()
        self.assertEqual(self.page.evaluate("commands"), ["build"])
        self.arrow.click()
        expect(self.action).to_have_text("Restart and update")
        self.action.click()
        expect(self.dialog).to_contain_text("Stop active tasks before restarting.")
        expect(self.action).to_be_enabled()
        self.assertEqual(self.page.evaluate("commands"), ["build", "restart"])

    def test_stale_poll_cannot_restore_an_old_build_action(self):
        self.bridge()
        self.arrow.click()
        self.page.evaluate("""() => {
          pywebview.api.get_update = () =>
            new Promise(resolve => { window.releasePoll = resolve; });
          dispatchEvent(new Event('focus'));
        }""")
        self.action.click()
        expect(self.action).to_be_hidden()
        self.page.evaluate("releasePoll({...release, state:'available'})")
        expect(self.dialog).to_contain_text("Building update")
        expect(self.action).to_be_hidden()
        self.assertEqual(self.page.evaluate("commands"), ["build"])


    def test_long_notes_and_title_bar_at_compact_widths(self):
        self.bridge()
        expect(self.arrow).to_be_visible()
        expect(self.arrow).to_have_css("background-color", "rgba(0, 0, 0, 0)")
        self.arrow.hover()
        expect(self.arrow).to_have_css("background-color", "rgba(0, 0, 0, 0)")
        self.page.evaluate("release.notes = 'long'.repeat(4000); dispatchEvent(new Event('focus'))")
        self.arrow.click()
        expect(self.page.locator("#updateNotes")).to_contain_text("longlong")
        for width in (320, 390, 621, 641, 768, 960, 1081, 1440):
            self.page.set_viewport_size({"width": width, "height": 600})
            self.assertTrue(self.page.evaluate("""() => {
              const dialog = document.querySelector('#updateDialog');
              const box = dialog.getBoundingClientRect();
              const steps = document.querySelector('#steps');
              const header = document.querySelector('header');
              return box.left >= 0 && box.right <= innerWidth && box.bottom <= innerHeight &&
                dialog.scrollWidth <= dialog.clientWidth && header.scrollWidth <= header.clientWidth &&
                (!steps || steps.scrollWidth <= steps.clientWidth + 1);
            }"""), width)
        self.page.locator("#updateDismiss").focus()
        self.page.keyboard.press("Shift+Tab")
        expect(self.page.locator("#updateNotes")).to_be_focused()
        self.page.keyboard.press("Shift+Tab")
        expect(self.action).to_be_focused()
        self.page.keyboard.press("Tab")
        expect(self.page.locator("#updateNotes")).to_be_focused()
        self.page.keyboard.press("Escape")
        self.page.get_by_role("button", name="Minimize", exact=True).click()
        self.assertEqual(self.page.evaluate("commands"), ["minimize"])

    def ready_to_restart(self):
        self.bridge()
        expect(self.arrow).to_be_visible()
        self.page.evaluate("release.state='ready'; dispatchEvent(new Event('focus'))")
        expect(self.arrow).to_have_accessible_name("Update ready")
        self.arrow.click()
        expect(self.action).to_have_text("Restart and update")

    def test_restart_requires_a_successful_save_and_quiet_generation(self):
        self.ready_to_restart()
        self.page.evaluate("genBusy=true")
        self.action.click()
        expect(self.dialog).to_contain_text("Wait for generation to finish")
        self.assertEqual(self.page.evaluate("commands"), [])
        self.page.evaluate("genBusy=false")
        self.fail = True
        self.action.click()
        expect(self.dialog).to_contain_text("Couldn’t save your workspace")
        expect(self.action).to_be_enabled()
        self.page.evaluate("dispatchEvent(new Event('focus'))")
        expect(self.dialog).to_contain_text("Couldn’t save your workspace")
        self.assertEqual(self.page.evaluate("commands"), [])
        self.fail = False
        self.action.click()
        expect(self.dialog).to_contain_text("Stop active tasks before restarting.")
        self.assertEqual(self.page.evaluate("commands"), ["restart"])
        self.assertEqual(len(self.posts), 1)

    def test_save_rejects_a_concurrent_workspace_change(self):
        self.ready_to_restart()
        def change_during_save(route):
            self.page.evaluate("state.upgradeBasis='fixture-change'")
            route.fulfill(json={"ok": True})
        self.page.route("**/api/workspace", change_during_save, times=1)
        self.action.click()
        expect(self.dialog).to_contain_text("workspace changed while saving")
        self.assertEqual(self.page.evaluate("commands"), [])
