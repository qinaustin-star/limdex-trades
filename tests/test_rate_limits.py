"""Provider timing contracts, using published examples and fake clocks."""
import importlib
import unittest
from unittest import mock


class RateLimitTests(unittest.TestCase):
    def setUp(self):
        try:
            self.rate = importlib.import_module("core.rate_limits")
        except ModuleNotFoundError:
            self.fail("provider-aware rate timing has not been implemented")

    def delay(self, profile, headers, body=None, status=429):
        return self.rate.rate_delay(profile, status, headers, body,
                                    wall_now=1800000000, fallback_delay=5)[0]

    def test_provider_reset_units_and_explicit_resource_rejection(self):
        self.assertEqual(self.delay("roblox_open_cloud", {"x-ratelimit-reset": "20"}), 20)
        self.assertEqual(self.delay("discord", {"X-RateLimit-Reset": "1800000020"}), 20)
        self.assertEqual(self.delay("rolimons_web", {"X-RateLimit-Reset": "1800000020"}), 20)
        self.assertEqual(self.delay("retry_after_only", {"X-RateLimit-Reset": "1800000020"}), 5)
        self.assertEqual(self.delay("discord", {
            "Retry-After": "1337", "X-RateLimit-Remaining": "9",
            "X-RateLimit-Reset-After": "64.57",
        }, {"retry_after": 1336.57, "global": False}), 1337)

    def test_dates_long_delays_and_bad_hints(self):
        from email.utils import formatdate
        self.assertEqual(self.delay("retry_after_only", {
            "Retry-After": formatdate(1800000120, usegmt=True)}), 120)
        self.assertEqual(self.delay("discord", {}, {"retry_after": 9000}), 9000)
        for invalid in ("nan", "inf", "-1", "garbage", "1e309"):
            self.assertEqual(self.delay("retry_after_only", {"Retry-After": invalid}), 5)
        self.assertEqual(self.delay("roblox_open_cloud", {
            "X-RateLimit-Limit": "1000, 1000;w=60",
            "X-RateLimit-Reset": "20, 30;w=60",
        }), 30)

    def test_success_only_exhausted_quota_defers_and_challenge_is_not_rate_limit(self):
        self.assertIsNone(self.delay("rolimons_web", {
            "X-RateLimit-Remaining": "895", "X-RateLimit-Reset": "1800009999",
        }, status=200))
        self.assertEqual(self.delay("rolimons_web", {
            "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1800000020",
        }, status=200), 20)
        self.assertIsNone(self.delay("discord", {"Retry-After": "20"}, status=403))
        self.assertIsNone(self.delay("rolimons_web", {
            "cf-mitigated": "challenge", "Retry-After": "20"}))

    def test_deadlines_do_not_shrink_and_stop_prevents_admission(self):
        scope = ("fixture", id(self))
        now = [100.0]
        with mock.patch.object(self.rate.time, "monotonic", side_effect=lambda: now[0]):
            self.rate.defer(scope, 120)
            self.rate.defer(scope, 5)
            self.assertEqual(self.rate.remaining(scope), 120)
            self.assertEqual(self.rate.remaining(("different", id(self))), 0)
            self.assertFalse(self.rate.wait_ready(scope, stop_check=lambda: True))
            def advance(seconds):
                now[0] += seconds
            self.assertTrue(self.rate.wait_ready(scope, sleep=advance))
            self.assertEqual(now[0], 220)


if __name__ == "__main__":
    unittest.main()
