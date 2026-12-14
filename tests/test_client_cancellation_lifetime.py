"""Run cancellation must not disable later inventory refreshes."""
from copy import deepcopy
import threading
from types import SimpleNamespace
from unittest import mock

from core import rate_limits
from core.roblox_api import RobloxClient
from executor.trade_bot import TradeBotService
from tests.test_trade_bot import CFG, _StableTmpTestCase


class ClientCancellationLifetimeTests(_StableTmpTestCase):
    def setUp(self):
        super().setUp()
        patch=mock.patch.dict(rate_limits._deadlines,{},clear=True)
        patch.start();self.addCleanup(patch.stop)
        with mock.patch.object(RobloxClient,'get_csrf_token',return_value=None):
            self.client=RobloxClient('fixture-cookie')
        self.client.log_fn=lambda message:None
        response=SimpleNamespace(status_code=200,headers={},json=lambda:{'items':[],'nextPageCursor':None})
        self.client.roblox_session.get=mock.Mock(return_value=response)
        self.bot=TradeBotService(self.client,deepcopy(CFG),log_fn=lambda message:None)
        self.addCleanup(self.cleanup_worker)

    def cleanup_worker(self):
        self.bot.stop()
        if self.bot._thread:self.bot._thread.join(timeout=3)
        self.client.roblox_session.close();self.client.rolimons_session.close()

    def test_inventory_refresh_recovers_after_an_active_worker_stops(self):
        entered=threading.Event();release=threading.Event()
        self.addCleanup(release.set)
        def run(**kwargs):
            entered.set();release.wait(3)
        with mock.patch.object(self.bot,'run',side_effect=run):
            self.bot.start();self.assertTrue(entered.wait(1))
            self.bot.stop()
            with self.assertRaisesRegex(RuntimeError,'request stopped'):
                list(self.client.iter_tradable_items(111))
            self.client.roblox_session.get.assert_not_called()
            release.set();self.bot._thread.join(timeout=3)
        self.assertFalse(self.bot.status()['running'])
        self.assertEqual(list(self.client.iter_tradable_items(111)),[])
        self.client.roblox_session.get.assert_called_once()

    def test_stop_after_a_completed_run_does_not_cancel_inventory_refresh(self):
        with mock.patch.object(self.bot,'run',return_value=None):
            self.bot.start();self.bot._thread.join(timeout=3)
        self.assertFalse(self.bot.status()['running'])
        self.bot.stop()
        self.assertEqual(list(self.client.iter_tradable_items(111)),[])
        self.client.roblox_session.get.assert_called_once()

    def test_existing_client_cancellation_policy_survives_a_run(self):
        self.client.stop_check=lambda:True
        with mock.patch.object(self.bot,'run',return_value=None):
            self.bot.start();self.bot._thread.join(timeout=3)
        self.assertFalse(self.bot.status()['running'])
        with self.assertRaisesRegex(RuntimeError,'request stopped'):
            list(self.client.iter_tradable_items(111))
        self.client.roblox_session.get.assert_not_called()
