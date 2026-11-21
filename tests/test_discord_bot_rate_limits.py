"""Actual bot REST helper behavior against synthetic published HTTP responses."""
from types import SimpleNamespace
import unittest
from unittest import mock
from core import discord_bot as bot
from core import rate_limits as rate


def reply(status, body=None, headers=None):
    return SimpleNamespace(status_code=status, ok=200 <= status < 300,
                           headers=headers or {}, json=lambda: body)


class BotRateTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(mock.patch.stopall)
        mock.patch.dict(rate._deadlines, {}, clear=True).start()
        for name in ("_buckets", "_denied"):
            if hasattr(bot, name):
                mock.patch.dict(getattr(bot, name), {}, clear=True).start()
        self.post = mock.patch.object(bot.requests, "post").start()

    def test_shared_resource_honors_longer_explicit_wait(self):
        self.post.return_value = reply(429, {"retry_after": 1336.57, "global": False}, {
            "Retry-After": "1337", "X-RateLimit-Remaining": "9",
            "X-RateLimit-Reset-After": "64.57", "X-RateLimit-Scope": "shared"})
        ok, status, wait = bot.post("synthetic", "1", {})
        self.assertFalse(ok)
        self.assertEqual(status, 429)
        self.assertEqual(wait, 1337)
        bot.post("synthetic", "1", {})
        self.assertEqual(self.post.call_count, 1)

    def test_global_cooldown_covers_other_channels_but_not_other_tokens(self):
        self.post.return_value = reply(429, {"retry_after": 120, "global": True})
        bot.post("synthetic", "1", {})
        bot.post("synthetic", "2", {})
        self.assertEqual(self.post.call_count, 1)
        bot.post("other-synthetic", "2", {})
        self.assertEqual(self.post.call_count, 2)

    def test_bucket_hash_does_not_merge_different_channels(self):
        self.post.return_value = reply(429, {"retry_after": 120}, {
            "X-RateLimit-Bucket": "same-hash", "X-RateLimit-Scope": "user"})
        bot.post("synthetic", "1", {})
        bot.post("synthetic", "2", {})
        self.assertEqual(self.post.call_count, 2)

    def test_success_is_preserved_but_exhausted_bucket_defers_next_request(self):
        self.post.return_value = reply(200, {"id": "123"}, {
            "X-RateLimit-Remaining": "0", "X-RateLimit-Reset-After": "20"})
        self.assertTrue(bot.post("synthetic", "1", {})[0])
        self.assertEqual(bot.post("synthetic", "1", {})[1], 429)
        self.assertEqual(self.post.call_count, 1)

    def test_unknown_rejection_is_not_given_a_retry_hint(self):
        self.post.return_value = reply(429, None)
        self.assertIsNone(bot.post("synthetic", "1", {})[2])

    def test_ambiguous_write_is_not_retried_and_auth_is_not_spammed(self):
        self.post.return_value = reply(503, None)
        with self.assertRaises(RuntimeError):
            bot.post("synthetic", "1", {})
        self.assertEqual(self.post.call_count, 1)
        self.post.reset_mock()
        self.post.return_value = reply(403, {"code": 50013, "message": "Missing Permissions"})
        bot.post("auth-synthetic", "1", {})
        bot.post("auth-synthetic", "1", {})
        self.assertEqual(self.post.call_count, 1)

    def test_unknown_live_creation_is_not_reposted_on_next_update(self):
        from executor.trade_bot import TradeBotService
        svc = object.__new__(TradeBotService)
        svc.bot_token, svc.bot_channel = "live-synthetic", "1"
        svc._live_msg_id, svc._live_last = None, 0
        svc._live_candidates, svc._status = 0, {}
        svc.print = lambda message: None
        self.post.return_value = reply(503)
        svc.live_webhook("Working", "one", force=True)
        svc.live_webhook("Working", "two", force=True)
        # Advancing/clearing the transport cooldown must not permit a duplicate create.
        rate._deadlines.clear()
        svc.live_webhook("Complete", "three", force=True)
        self.assertEqual(self.post.call_count, 1)
