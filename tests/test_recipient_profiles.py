"""Public player contract, bounded admission, local cache and privacy."""
from pathlib import Path
import json
import threading
import time
from unittest import mock

from core import recipient_metrics as profiles
from tests.test_trade_bot import _StableTmpTestCase


def response(status=200, headers=None, **data):
    reply = mock.Mock(status_code=status, headers=headers or {})
    reply.json.return_value = data
    return reply


class ProfileTests(_StableTmpTestCase):
    def setUp(self):
        super().setUp()
        self.cache = Path(self._tmp) / profiles.CACHE_NAME
        self.filters = dict(min_inventory_value=45000, max_inventory_value=72000,
                            min_trade_ads=0, max_trade_ads=11)
        self.enterContext(mock.patch.object(profiles, "SCOPE", ("test", self._tmp)))

    def make(self):
        return profiles.RecipientProfiles(self.filters, lambda: False)

    def test_anonymous_get_exact_contract_and_minimal_cache(self):
        with mock.patch.object(profiles.requests, "Session") as factory:
            session = factory.return_value
            session.get.return_value = response(success=True, value=45000, num_trade_ads=11,
                                                rap=999999, name="not stored", privacy_enabled=False)
            with self.make() as lookup:
                self.assertEqual(lookup.select([29, "29", "", None, 0, False, "2/3", "04"]), {"29"})
                self.assertFalse(lookup.excluded(29))
                self.assertTrue(lookup.excluded(666))
            session.get.assert_called_once_with(profiles.PLAYER_URL + "29",
                                                timeout=(2.5, 4), allow_redirects=False)
            session.cookies.clear.assert_called_once()
            self.assertFalse(session.trust_env)
            session.close.assert_called_once()
        cache = json.loads(self.cache.read_text())
        self.assertEqual(list(cache), ["29"])
        self.assertEqual(cache["29"][1:], [45000, 11])
        self.assertNotIn("not stored", self.cache.read_text())

    def test_zero_missing_and_private_values_are_distinct(self):
        data = {1: (45000, 12), 2: (72000, None), 3: (None, 0), 4: (72000, 11), 5: (44000, 10)}
        with mock.patch.object(profiles.RecipientProfiles, "_fetch", side_effect=lambda uid: data[int(uid)]):
            with self.make() as lookup:
                self.assertEqual(lookup.select(data), {"4"})
        self.filters["include_unknown_recipients"] = True
        with self.make() as lookup:
            self.assertEqual(lookup.select(data), {"2", "3", "4"})
        self.filters = {"max_trade_ads": 0}
        with self.make() as lookup:
            self.assertEqual(lookup.select(data), {"3"})
        self.assertEqual(profiles._parse(response(success=True, privacy_enabled=True, value=50000,
                                                   num_trade_ads=0)), (None, 0))
        self.assertEqual(profiles._parse(response(404, success=False, code=1)), (None, None))

    def test_cache_refreshes_only_expired_missing_and_bad_entries(self):
        now = int(time.time())
        self.cache.write_text(json.dumps({
            "11": [now, 45000, 1], "12": [now - profiles.CACHE_SECONDS, 45000, 0],
            "13": [now + 500, 45000, 0], "14": [now, False, 0], "15": [now, 123]}))
        with mock.patch.object(profiles.RecipientProfiles, "_fetch", return_value=(52000, 3)) as request:
            with self.make() as lookup:
                self.assertEqual(lookup.select(range(11, 17)), set(map(str, range(11, 17))))
            self.assertCountEqual([c.args[0] for c in request.call_args_list], map(str, range(12, 17)))
            self.filters["max_trade_ads"] = 1
            with self.make() as changed:
                self.assertEqual(changed.select(range(11, 17)), {"11"})
            self.assertEqual(request.call_count, 5)
        self.assertFalse(lookup.excluded(13))
        self.assertTrue(changed.excluded(13))

    def test_corrupt_cache_and_unwritable_storage_do_not_disable_limits(self):
        self.cache.write_text("invalid")
        with mock.patch.object(profiles.RecipientProfiles, "_fetch", return_value=(100, 3)), \
                mock.patch.object(profiles.state, "_write_atomic", side_effect=PermissionError):
            with self.make() as lookup:
                self.assertFalse(lookup.select([5]))
        self.assertFalse(lookup.saved)
        self.assertTrue(lookup.excluded(5))

    def test_response_errors_never_become_allowed_missing_data(self):
        self.filters["include_unknown_recipients"] = True
        malformed = response()
        malformed.json.side_effect = ValueError("secret")
        for bad in (malformed, response(302), response(403), response(500), response(404),
                    response(success=False), response(success=True, rap=45000),
                    response(success=True, value=True), response(success=True, num_trade_ads=-1),
                    response(success=True, value="secret"), response(headers={"cf-mitigated":"challenge"})):
            with self.subTest(bad=bad), self.assertRaises(profiles.MetricsError) as error:
                profiles._parse(bad)
            self.assertNotIn("secret", str(error.exception))
        with mock.patch.object(profiles.requests.Session, "get",
                               side_effect=profiles.requests.Timeout("secret")):
            with self.assertRaises(profiles.MetricsError) as error, self.make() as lookup:
                lookup.select([25])
            self.assertNotIn("secret", str(error.exception))
            self.assertTrue(lookup.excluded(25))
        self.assertFalse(self.cache.exists())

    def test_concurrency_and_no_speculative_overflow(self):
        barrier = threading.Barrier(min(6, profiles.WORKERS))
        def fetch(uid):
            if int(uid) <= barrier.parties:
                barrier.wait(timeout=2)
            return (50000, 1)
        with mock.patch.object(profiles.RecipientProfiles, "_fetch", side_effect=fetch) as request:
            with self.make() as lookup:
                self.assertEqual(lookup.select(range(1, 500), limit=6), set("123456"))
                self.assertEqual(request.call_count, 6)
                self.assertEqual(lookup.select([1, 3, 5, 30], limit=2), {"1", "3"})
                self.assertEqual(request.call_count, 6)

    def test_rate_limit_stops_new_requests_without_sleeping(self):
        with mock.patch.object(profiles.requests.Session, "get",
                               return_value=response(429, {"Retry-After": "60"})) as request:
            with self.assertRaises(profiles.MetricsError), self.make() as lookup:
                lookup.select([12])
            self.assertGreater(profiles.rate.remaining(profiles.SCOPE), 55)
            with self.assertRaises(profiles.MetricsError), self.make() as next_run:
                next_run.select([13])
            self.assertEqual(request.call_count, 1)

    def test_last_permitted_response_is_still_usable_while_cooling_down(self):
        now = int(time.time())
        headers = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(now + 500)}
        with mock.patch.object(profiles.requests.Session, "get",
                               return_value=response(200, headers, success=True, value=45000, num_trade_ads=1)) as get:
            with self.make() as run:
                self.assertEqual(run.select([45]), {"45"})
            with self.make() as cached:
                self.assertEqual(cached.select([45]), {"45"})
            self.assertGreater(profiles.rate.remaining(profiles.SCOPE), 490)
            self.assertEqual(get.call_count, 1)

    def test_retry_a_disconnected_read_once(self):
        with mock.patch.object(profiles.requests.Session, "get", side_effect=[
                profiles.requests.ConnectionError(), response(success=True, value=45000, num_trade_ads=11)
        ]) as get, self.make() as lookup:
            self.assertEqual(lookup.select([12]), {"12"})
            self.assertEqual(get.call_count, 2)

    def test_capped_selection_reserves_pending_slots_before_cached_users(self):
        self.cache.write_text(json.dumps({"2": [int(time.time()), 50000, 2],
                                          "3": [int(time.time()), 60000, 1]}))
        with mock.patch.object(profiles.RecipientProfiles, "_fetch", return_value=(45000, 1)) as get, \
                self.make() as lookup:
            self.assertEqual(lookup.select([1, 2, 3, 4], limit=2), {"1", "2"})
            get.assert_called_once_with("1")

    def test_profile_404_never_hides_a_bad_endpoint(self):
        with self.assertRaises(profiles.MetricsError):
            profiles._parse(response(404, success=False, code=3, message="Not found"))
