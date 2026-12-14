"""Service-scoped native writes use synthetic credentials and disposable files."""
import json
from pathlib import Path
from unittest import mock

from tests.test_native_host import StableTmpTestCase, GOOD_COOKIE, GOOD_JWT, GOOD_ID, native_host


class ServiceScopedHost(StableTmpTestCase):
    def setUp(self):
        super().setUp()
        self.tb = Path(self._cfg)
        self.ra = Path(self._tmp) / 'rolimons-config.json'
        self.tb.write_text(json.dumps({'credentials': {'opt_secret': 'fixture-totp', 'roblox_cloud_api_key': 'fixture-key'},
                                      'rolimons': {'roli_verification': 'old.roli.token'}, 'app': {'user_id': 1001}}), encoding='utf-8')
        self.ra.write_text(json.dumps({'poster': {'player_id': 1001, 'roli_verification': 'old.roli.token'},
                                      'adurite': {'cookies': {'old': 'keep'}}}), encoding='utf-8')
        native_host.rolimons_poster_paths = lambda: [str(self.ra)]

    def send(self, services, **values):
        return native_host.handle_message(json.dumps({'services': services, **values}).encode())

    def test_roblox_selection_ignores_all_other_service_fields(self):
        reply = self.send(['roblox'], roblox_cookie=GOOD_COOKIE, user_id=GOOD_ID,
                          roli_verification=GOOD_JWT, adurite_cookies={'unexpected': 'ignored'},
                          routility_cookies={'unexpected': 'ignored'})
        self.assertTrue(reply['ok'])
        tb, ra = json.loads(self.tb.read_text()), json.loads(self.ra.read_text())
        self.assertEqual(tb['credentials']['roblox_cookie'], GOOD_COOKIE)
        self.assertEqual(tb['credentials']['opt_secret'], 'fixture-totp')
        self.assertEqual(tb['credentials']['roblox_cloud_api_key'], 'fixture-key')
        self.assertEqual(tb['rolimons']['roli_verification'], 'old.roli.token')
        self.assertEqual(ra['poster']['roli_verification'], 'old.roli.token')
        self.assertEqual(ra['adurite']['cookies'], {'old': 'keep'})
        self.assertFalse((self.ra.parent / 'routility-session.json').exists())

    def test_rolimons_selection_preserves_existing_roblox_identity(self):
        reply = self.send(['rolimons'], roli_data='fixture-data', roli_verification=GOOD_JWT,
                          roblox_cookie=GOOD_COOKIE, user_id=GOOD_ID)
        self.assertTrue(reply['ok'])
        tb, ra = json.loads(self.tb.read_text()), json.loads(self.ra.read_text())
        self.assertEqual(tb['app']['user_id'], 1001)
        self.assertNotIn('roblox_cookie', tb['credentials'])
        self.assertEqual(ra['poster']['player_id'], 1001)
        self.assertNotIn('roblox_cookie', ra['poster'])
        self.assertEqual(ra['poster']['roli_verification'], GOOD_JWT)

    def test_adurite_selection_does_not_access_trade_bot_paths(self):
        before = self.tb.read_bytes()
        with mock.patch.object(native_host, 'config_paths', side_effect=AssertionError('Trade Bot must not be accessed')):
            reply = self.send(['adurite'], adurite_cookies={'session': 'fixture-adurite'}, roblox_cookie=GOOD_COOKIE)
        self.assertTrue(reply['ok'])
        self.assertEqual(self.tb.read_bytes(), before)
        ra = json.loads(self.ra.read_text())
        self.assertEqual(ra['adurite']['cookies']['session'], 'fixture-adurite')
        self.assertNotIn('roblox_cookie', ra['poster'])

    def test_routility_session_and_logout_leave_both_configs_byte_identical(self):
        tb, ra = self.tb.read_bytes(), self.ra.read_bytes()
        session = self.ra.parent / 'routility-session.json'
        for jar in ({'session': 'fixture-routility'}, {}):
            reply = self.send(['routility'], routility_cookies=jar, roblox_cookie=GOOD_COOKIE)
            self.assertTrue(reply['ok'])
            self.assertEqual(reply['files'], 1)
            self.assertEqual(json.loads(session.read_text()), jar)
            self.assertEqual(self.tb.read_bytes(), tb)
            self.assertEqual(self.ra.read_bytes(), ra)

    def test_empty_or_invalid_selection_never_writes(self):
        before = self.tb.read_bytes(), self.ra.read_bytes()
        for chosen in ([], ['unknown'], 'roblox', [None]):
            reply = self.send(chosen, roblox_cookie=GOOD_COOKIE)
            self.assertEqual(reply['ok'], chosen == [])
            self.assertEqual((self.tb.read_bytes(), self.ra.read_bytes()), before)
        self.assertFalse((self.ra.parent / 'routility-session.json').exists())
