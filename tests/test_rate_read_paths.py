"""Exercise real read paths with fake HTTP, time, and isolated rate state."""
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from core import rate_limits as rate
from core.roblox_api import RobloxClient


def response(status=200, data=None, headers=None, text=None):
    return SimpleNamespace(status_code=status, headers=headers or {},
        text=json.dumps(data) if text is None else text,
        json=lambda: data)


class RateReadTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.stopped = False
        self.calls = []
        self.addCleanup(mock.patch.stopall)
        mock.patch.dict(rate._deadlines, {}, clear=True).start()
        mock.patch.object(rate, "time", SimpleNamespace(
            monotonic=lambda: self.now, time=lambda: 1800000000)).start()
        mock.patch("core.roblox_api.time.sleep", side_effect=self.advance).start()
        self.client = object.__new__(RobloxClient)
        self.client.log_fn = lambda message: None
        self.client.stop_check = lambda: self.stopped
        self.client._stoppable_sleep = self.advance
        self.client.cloud_api_key = "synthetic-key"
        self.client.rolimons_item_values = {}
        self.client.roblox_session = mock.Mock()
        self.client.rolimons_session = mock.Mock()

    def advance(self, seconds):
        self.now += seconds

    def http(self, responses):
        queue = iter(responses)
        def request(url, **kwargs):
            self.calls.append((url, self.now))
            return next(queue)
        return request

    def test_owner_uses_full_hint_not_flat_ten_seconds(self):
        self.client.rolimons_session.get.side_effect = self.http([
            response(429, headers={"Retry-After": "120"}),
            response(text='var bc_copies_data = {"num_bc_copies":0,"owner_ids":[],"bc_uaids":[]};'),
        ])
        self.assertEqual(self.client.fetch_bc_copies_data(101)["num_bc_copies"], 0)
        self.assertEqual([time for _, time in self.calls], [100, 220])

    def test_cloud_retries_same_page_without_truncating_inventory(self):
        row = {"assetDetails": {"assetId": "101", "instanceId": "1",
               "collectibleDetails": {"instanceId": "copy"}}}
        request = self.http([
            response(data={"inventoryItems": [row], "nextPageToken": "second"}),
            response(429, {"code": "RESOURCE_EXHAUSTED"},
                     {"x-ratelimit-reset": "20"}),
            response(data={"inventoryItems": [row]}),
        ])
        with mock.patch("core.roblox_api.requests.get", side_effect=request):
            result = self.client.fetch_cloud_v2_inventory(7)
        self.assertIsNotNone(result)
        self.assertEqual(len(result), 2)
        self.assertEqual(self.calls[1][0], self.calls[2][0])
        self.assertEqual([t for _, t in self.calls], [100, 100, 120])

    def test_thumbnails_honor_hint_and_stop_before_retry(self):
        self.client.roblox_session.get.side_effect = self.http([
            response(429, headers={"Retry-After": "45"}), response(data={"data": []})])
        self.assertEqual(self.client._thumbnail_get("https://thumbnails.roblox.com/fixture").status_code, 200)
        self.assertEqual([t for _, t in self.calls], [100, 145])
        self.calls.clear()
        def stop_on_response(url, **kwargs):
            self.calls.append(url)
            self.stopped = True
            return response(429, headers={"Retry-After": "9000"})
        self.client.roblox_session.get.side_effect = stop_on_response
        self.assertIsNone(self.client._thumbnail_get("https://thumbnails.roblox.com/fixture"))
        self.assertEqual(len(self.calls), 1)

    def test_success_with_remaining_capacity_does_not_wait_for_reset(self):
        self.client.roblox_session.get.side_effect = self.http([
            response(data={}, headers={"x-ratelimit-remaining": "9",
                                      "x-ratelimit-reset": "1800009000"})])
        self.client._thumbnail_get("https://thumbnails.roblox.com/fixture")
        self.assertEqual(self.now, 100)

    def test_unfinished_cloud_operation_is_unknown_not_empty(self):
        pending = response(data={"path": "v2/operations/fixture", "done": False})
        with mock.patch("core.roblox_api.requests.get", side_effect=self.http([pending] * 11)):
            self.assertIsNone(self.client.fetch_cloud_v2_inventory(7))

    def test_cloud_missing_key_is_unknown(self):
        self.client.cloud_api_key = ""
        with mock.patch("core.roblox_api.requests.get") as get:
            self.assertIsNone(self.client.fetch_cloud_v2_inventory(7))
            get.assert_not_called()
    def test_cloud_completed_operation_errors_are_unknown(self):
        pending = response(data={"path": "v2/operations/fixture", "done": False})
        for failure in ({"done": True, "error": {"code": 13}},
                        {"done": True}, {"done": True, "response": None}):
            with self.subTest(operation=failure), \
                 mock.patch("core.roblox_api.requests.get",
                            side_effect=self.http([pending, response(data=failure)])):
                self.assertIsNone(self.client.fetch_cloud_v2_inventory(7))
        with mock.patch("core.roblox_api.requests.get", return_value=response(
                data={"path": "v2/operations/fixture", "done": True, "error": {"code": 13}})):
            self.assertIsNone(self.client.fetch_cloud_v2_inventory(7))

    def test_names_stop_all_batches_on_terminal_auth_or_challenge(self):
        self.client.x_csrf_token = "synthetic"
        for status, headers in ((401, {}), (403, {}), (403, {"cf-mitigated": "challenge"})):
            with self.subTest(status=status, headers=headers):
                self.calls.clear()
                self.client.roblox_session.post.side_effect = self.http([
                    response(status, {}, headers)] * 9)
                cache = {"999": "Cached name"}
                result = self.client.resolve_item_names(
                    {str(i): {} for i in range(1, 202)}, cache)
                self.assertEqual(result.get("999"), "Cached name")
                self.assertEqual(len(self.calls), 1, (status, headers))

    def test_names_keep_explicit_csrf_refresh_and_read_retry_timing(self):
        self.client.x_csrf_token = "synthetic"
        self.client.roblox_session.post.side_effect = self.http([
            response(403, {}, {"x-csrf-token": "fresh-synthetic"}),
            response(429, {}, {"Retry-After": "120"}),
            response(data={"data": [{"id": 101, "name": "Resolved name"}]}),
        ])
        result = self.client.resolve_item_names({"101": {}}, {})
        self.assertEqual(result["101"], "Resolved name")
        self.assertEqual([t for _, t in self.calls], [100, 100, 220])
        self.assertEqual(self.client.x_csrf_token, "fresh-synthetic")

    def test_trade_classifier_records_hint_without_sleeping_and_rejects_unknown_body(self):
        r = response(429, {"errors": [{"code": 0, "message": "Too many requests"}]},
                     {"Retry-After": "120"})
        self.assertEqual(self.client._classify_429(r, "fixture", "send"), "TOO_MANY_REQUESTS")
        self.assertEqual(self.now, 100)
        self.assertEqual(rate.remaining(self.client._trade_rate_scope()), 120)
        self.assertFalse(self.client._classify_429(response(429, text="<html>gateway</html>"),
                                                 "fixture", "send"))
        self.assertEqual(self.client._classify_429(
            response(429, {"errors": [{"code": 14}]}), "fixture", "send"), "TRADE_LIMIT")

    def test_known_trade_cooldown_admits_no_new_post(self):
        self.client.x_csrf_token = "fixture"
        rate.defer(self.client._trade_rate_scope(), 120)
        self.assertEqual(self.client.execute_trade_send(
            {}, "fixture", "7", "fixture", lambda *a: None, lambda *a: None),
            "TOO_MANY_REQUESTS")
        self.client.roblox_session.post.assert_not_called()
