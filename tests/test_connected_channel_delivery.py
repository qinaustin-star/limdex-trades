"""Channel routing and message transport with synthetic destinations only."""
import io
import json
from types import SimpleNamespace
import unittest
from unittest import mock

import requests

from core import discord_bot as bot, discord_connect, rate_limits as rate

HANDLE = "limdex-hook:fixture:42"
CHANNEL = "42"
SECRET = "offline-placeholder"
HOOK = ("123", SECRET)


def response(status=200, body=None):
    return SimpleNamespace(status_code=status, headers={}, json=lambda: body)


class RouteRevalidationTests(unittest.TestCase):
    def test_old_route_cannot_post_after_reconnecting_the_same_channel(self):
        with mock.patch.object(discord_connect, "offline", return_value=False), \
                mock.patch.object(discord_connect.vault, "notification_target",
                                  return_value=(CHANNEL, HOOK[0])), \
                mock.patch.object(discord_connect.vault, "lookup", return_value=HOOK) as lookup, \
                mock.patch.object(requests, "post", return_value=response()) as post:
            handle, channel = discord_connect.resolve("trades", "legacy", "old")
            self.assertTrue(bot.post(handle, channel, {})[0])
            lookup.return_value = ("456", "new-fixture")
            self.assertEqual(bot.post(handle, channel, {}), (False, 403, None))
            post.assert_called_once()


class ChannelDeliveryTests(unittest.TestCase):
    def setUp(self):
        for mapping in (rate._deadlines, bot._buckets, bot._denied):
            self.enterContext(mock.patch.dict(mapping, {}, clear=True))
        self.enterContext(mock.patch.object(requests.Session, "request",
                                           side_effect=AssertionError("network")))
        self.snapshot = self.enterContext(mock.patch.object(
            discord_connect, "snapshot", return_value={"configured": False}))
        self.target = self.enterContext(mock.patch.object(
            discord_connect, "webhook_target", return_value=HOOK))
        self.post = self.enterContext(mock.patch.object(
            requests, "post", return_value=response(200, {"id": "321"})))

    def test_components_and_attachments_keep_approved_mentions(self):
        data = io.BytesIO(b"fixture")
        data.read()
        payload = {"flags": 32768, "components": [{"type": 17}],
                   "allowed_mentions": {"parse": [], "users": ["1234"]}}
        files = {"files[0]": ("card.png", data, "image/png")}
        self.assertTrue(bot.post(HANDLE, CHANNEL, payload, files)[0])
        self.target.assert_called_once_with(HANDLE, CHANNEL)
        self.assertEqual(data.tell(), 0)
        self.assertEqual(self.post.call_args.args[0], f"{bot.API}/webhooks/123/{SECRET}")
        kwargs = self.post.call_args.kwargs
        self.assertNotIn("Authorization", kwargs.get("headers", {}))
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["params"], {"wait": "true", "with_components": "true"})
        self.assertEqual(json.loads(kwargs["data"]["payload_json"]), payload)
        self.assertIs(kwargs["files"], files)

    def test_disconnected_or_invalid_destination_never_falls_back_to_bot(self):
        for invalid in (None, ("12/34", SECRET), ("123", "../invalid")):
            self.target.return_value = invalid
            self.assertEqual(bot.post(HANDLE, CHANNEL, {}), (False, 403, None))
        self.post.assert_not_called()

    def test_queued_bot_posts_stop_on_connection_or_unreadable_store(self):
        self.snapshot.return_value = {"configured": True}
        self.assertEqual(bot.post("legacy", "44", {}), (False, 403, None))
        self.snapshot.side_effect = discord_connect.vault.VaultError("unavailable")
        self.assertEqual(bot.post("legacy", "44", {}), (False, 403, None))
        self.post.assert_not_called()

    def test_global_webhook_cooldown_does_not_block_a_bot(self):
        self.post.return_value = response(429, {"retry_after": 31, "global": True})
        self.assertEqual(bot.post(HANDLE, CHANNEL, {})[2], 31)
        self.target.return_value = ("456", "different-fixture")
        self.assertEqual(bot.post("limdex-hook:fixture:43", "43", {})[1], 429)
        self.post.assert_called_once()
        self.post.return_value = response(200)
        self.assertTrue(bot.post("legacy", "44", {})[0])
        self.assertEqual(self.post.call_args.kwargs["headers"]["Authorization"], "Bot legacy")
        self.assertEqual(self.post.call_args.args[0], f"{bot.API}/channels/44/messages")

    def test_shared_webhook_bucket_across_features(self):
        self.post.return_value = response(429, {"retry_after": 45})
        self.assertEqual(bot.post(HANDLE, CHANNEL, {})[1], 429)
        self.assertEqual(bot.post("limdex-hook:another:42", CHANNEL, {})[1], 429)
        self.post.assert_called_once()

    def test_transport_errors_and_rate_state_never_include_hook_secret(self):
        self.post.side_effect = requests.Timeout(f"{bot.API}/webhooks/123/{SECRET}")
        with self.assertRaises(bot.DeliveryUnknown) as caught:
            bot.post(HANDLE, CHANNEL, {})
        self.assertNotIn(SECRET, str(caught.exception))
        self.post.assert_called_once()
        self.assertNotIn(SECRET, repr((rate._deadlines, bot._buckets, bot._denied)))

    def test_repeated_missing_hook_rejected_locally_but_replacement_works(self):
        self.post.return_value = response(404)
        self.assertFalse(bot.post(HANDLE, CHANNEL, {})[0])
        self.assertFalse(bot.post(HANDLE, CHANNEL, {})[0])
        self.post.assert_called_once()
        self.target.return_value = ("789", "new-fixture")
        self.post.return_value = response(200)
        self.assertTrue(bot.post("limdex-hook:new:42", CHANNEL, {})[0])
        self.assertEqual(self.post.call_count, 2)

    def test_live_message_edits_and_changes_destination_without_cross_edits(self):
        from executor.trade_bot import TradeBotService
        service = TradeBotService.__new__(TradeBotService)
        service.bot_token = service.bot_channel = ""
        service._live_msg_id, service._live_last = None, 0
        service._live_candidates, service._status = 0, {}
        service.print = self.fail
        with mock.patch.object(discord_connect, "resolve", return_value=(HANDLE, CHANNEL)) as resolve, \
                mock.patch.object(requests, "patch", return_value=response()) as edit:
            service.live_webhook("Preparing", force=True)
            resolve.assert_called_once_with("trades", "", "")
            self.assertEqual(service._live_msg_id, "321")
            self.assertEqual(self.post.call_args.kwargs["json"]["allowed_mentions"], {"parse": []})
            service.live_webhook("Ready", force=True)
            self.assertEqual(edit.call_args.args[0], f"{bot.API}/webhooks/123/{SECRET}/messages/321")
            self.assertFalse(edit.call_args.kwargs["allow_redirects"])
            self.assertNotIn("Authorization", edit.call_args.kwargs.get("headers", {}))
            resolve.return_value = ("limdex-hook:fixture:43", "43")
            self.target.return_value = ("456", "other-fixture")
            self.post.return_value = response(200, {"id": "678"})
            service.live_webhook("Finished", force=True)
            self.assertEqual(service._live_msg_id, "678")
            self.assertEqual(self.post.call_count, 2)
            edit.assert_called_once()

    def test_uncertain_creation_never_reposts(self):
        from executor.trade_bot import TradeBotService
        service = TradeBotService.__new__(TradeBotService)
        service.bot_token = service.bot_channel = ""
        service._live_msg_id, service._live_last = None, 0
        service._live_candidates, service._status = 0, {}
        service.print = mock.Mock()
        self.post.side_effect = requests.Timeout(SECRET)
        with mock.patch.object(discord_connect, "resolve", return_value=(HANDLE, CHANNEL)):
            service.live_webhook("Preparing", force=True)
            service.live_webhook("Finished", force=True)
        self.post.assert_called_once()
        self.assertNotIn(SECRET, str(service.print.call_args))

    def test_cards_and_plain_messages_use_connected_route(self):
        import threading
        from core import trade_card
        from executor.trade_bot import TradeBotService
        service = TradeBotService.__new__(TradeBotService)
        service.bot_token = service.bot_channel = ""
        service.client = SimpleNamespace()
        service.print = self.fail
        service._stop_event = threading.Event()
        with mock.patch.object(discord_connect, "resolve", return_value=(HANDLE, CHANNEL)), \
                mock.patch.object(trade_card, "render_trade_card", return_value=b"synthetic"):
            service.send_discord_webhook("fixture")
            self.assertEqual(self.post.call_args.kwargs["json"]["allowed_mentions"], {"parse": []})
            service._post_trade_card(1, "fixture", {}, 0, {}, 0)
            self.assertEqual(self.post.call_count, 2)
            self.assertIn("trade.png", self.post.call_args.kwargs["data"]["payload_json"])
