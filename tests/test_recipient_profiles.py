"""Public player contract, bounded admission, local cache and privacy."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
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
        self.enterContext(mock.patch.object(profiles, "_budget", profiles._ProfileBudget()))
        self.stopping = threading.Event()

    def make(self):
        return profiles.RecipientProfiles(self.filters, self.stopping.is_set)

    def wait_for_pause(self, run, checked=0):
        deadline = time.perf_counter() + 2
        while (not run.waiting_seconds or run.checked < checked) and time.perf_counter() < deadline:
            time.sleep(.005)
        self.assertGreater(run.waiting_seconds, 0)
        self.assertEqual(run.checked, checked)

    def cancel_paused(self, run, pending, checked=0):
        try:
            self.wait_for_pause(run, checked)
            self.assertFalse(pending.done())
        finally:
            self.stopping.set()
        with self.assertRaisesRegex(profiles.MetricsError, "stopped"):
            pending.result(timeout=1)
        self.assertEqual(run.waiting_seconds, 0)

    def assert_pauses(self, ids, checked=0):
        with self.make() as run, ThreadPoolExecutor(1) as pool:
            self.cancel_paused(run, pool.submit(run.select, ids), checked)
        self.stopping.clear()
        return run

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

    def test_rate_limit_wait_is_cancellable_and_shared_between_preparations(self):
        with mock.patch.object(profiles.requests.Session, "get",
                               return_value=response(429, {"Retry-After": "60"})) as request:
            self.assert_pauses([12])
            self.assertGreater(profiles.rate.remaining(profiles.SCOPE), 55)
            self.assert_pauses([13])
            self.assertEqual(request.call_count, 1)

    def test_short_rejection_retries_same_profile_and_keeps_long_allowance(self):
        origin = 1800000000
        headers = {"Date": formatdate(origin, usegmt=True), "X-RateLimit-Limit": "900",
                   "X-RateLimit-Remaining": "2", "X-RateLimit-Reset": str(origin + 600)}
        rejection = {"X-RateLimit-Limit": "40", "Retry-After": "39", "X-RateLimit-Remaining": "0"}
        with mock.patch.object(profiles.time, "monotonic", return_value=100) as clock, \
                mock.patch.object(profiles.requests.Session, "get", side_effect=[
                    response(headers=headers, success=True, value=45000, num_trade_ads=1),
                    response(429, rejection),
                    response(headers={"X-RateLimit-Remaining": "899"}, success=True, value=55000, num_trade_ads=2)
                ]) as get, self.make() as run, ThreadPoolExecutor(1) as pool:
            self.assertEqual(run.select([1]), {"1"})
            pending = pool.submit(run.select, [2])
            try:
                self.wait_for_pause(run, 1)
                self.assertEqual(run.waiting_seconds, 39)
                self.assertEqual(get.call_count, 2)
                self.assertTrue(run.excluded(2))
                clock.return_value = 139
                self.assertEqual(pending.result(timeout=2), {"2"})
                self.assertEqual(run.waiting_seconds, 0)
                self.assertEqual(get.call_args_list[1], get.call_args_list[2])
                self.assertEqual(run.fetched, 2)
                self.assertEqual(profiles._budget._left, 0)
                self.assertEqual(profiles._budget._until, 700)
            finally:
                self.stopping.set()

    def test_repeated_limits_are_bounded_and_respect_reset_and_fallback(self):
        origin = 1800000000
        reset = {"Date": formatdate(origin, usegmt=True), "X-RateLimit-Reset": str(origin + 5)}
        starts = []
        with mock.patch.object(profiles.time, "monotonic", return_value=100) as clock:
            def reject(*args, **kwargs):
                starts.append(clock.return_value)
                return response(429, reset if len(starts) == 1 else {})
            def advance(deadline):
                clock.return_value = deadline
            with mock.patch.object(profiles.requests.Session, "get", side_effect=reject), \
                    self.make() as run, mock.patch.object(run, "_waiting", side_effect=advance):
                with self.assertRaisesRegex(profiles.MetricsError, "Retry in"):
                    run.select([1])
                self.assertEqual(starts, [100, 105, 165])
                self.assertEqual(run.checked, 0)
                self.assertTrue(run.excluded(1))
                self.assertFalse(self.cache.exists())

    def test_challenge_is_never_retried_as_a_rate_limit(self):
        with mock.patch.object(profiles.requests.Session, "get",
                               return_value=response(429, {"cf-mitigated": "challenge"})) as get, \
                self.make() as run:
            with self.assertRaisesRegex(profiles.MetricsError, "unavailable"):
                run.select([1])
            self.assertEqual(get.call_count, 1)
            self.assertEqual(profiles.rate.remaining(profiles.SCOPE), 0)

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

    def test_parallel_requests_wait_for_first_miss_and_reserve_the_last_slots(self):
        first = threading.Event()
        release = threading.Event()
        together = threading.Barrier(2)
        def serve(url, **kwargs):
            if not first.is_set():
                first.set()
                self.assertTrue(release.wait(3))
                return response(headers={"X-RateLimit-Remaining": "2"}, success=True, value=45000, num_trade_ads=1)
            together.wait(3)
            # Neither a HIT nor a response that arrives late can add slots.
            return response(headers={"X-RateLimit-Remaining": "899", "CF-Cache-Status": "HIT"},
                            success=True, value=45000, num_trade_ads=1)

        with mock.patch.object(profiles.requests.Session, "get", side_effect=serve) as get:
            with self.make() as run, ThreadPoolExecutor(1) as pool:
                pending = pool.submit(run.select, [1, 2, 3])
                try:
                    self.assertTrue(first.wait(2))
                    self.assertEqual(get.call_count, 1)
                finally:
                    release.set()
                self.assertEqual(pending.result(timeout=4), {"1", "2", "3"})
            self.assert_pauses([4])
            with self.make() as cached:
                self.assertEqual(cached.select([1, 2, 3]), {"1", "2", "3"})
            self.assertEqual(get.call_count, 3)

    def test_budget_is_atomic_when_more_workers_than_slots_are_waiting(self):
        replies = [response(headers={"X-RateLimit-Remaining": str(left)}, success=True,
                            value=45000, num_trade_ads=1) for left in [2, 899, 899]]
        with mock.patch.object(profiles.requests.Session, "get", side_effect=replies) as get:
            run = self.assert_pauses(range(1, 150), checked=3)
            self.assertEqual(get.call_count, 3)
            self.assertTrue(run.excluded(1))
            self.assertEqual(len(json.loads(self.cache.read_text())), 3)

    def test_headerless_and_cached_responses_cannot_start_a_burst(self):
        started = threading.Event()
        release = threading.Event()
        def serve(url, **kwargs):
            if url.endswith("/1"):
                return response(success=True, value=45000, num_trade_ads=1)
            if url.endswith("/2"):
                return response(headers={"CF-Cache-Status": "HIT", "X-RateLimit-Remaining": "899"},
                                success=True, value=45000, num_trade_ads=1)
            started.set()
            self.assertTrue(release.wait(3))
            headers = {"CF-Cache-Status": "EXPIRED", "X-RateLimit-Remaining": "0"}
            return response(headers=headers, success=True, value=45000, num_trade_ads=1)

        with mock.patch.object(profiles.requests.Session, "get", side_effect=serve) as get, \
                self.make() as run, ThreadPoolExecutor(1) as pool:
            self.assertEqual(run.select([1]), {"1"})
            pending = pool.submit(run.select, range(2, 12))
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(get.call_count, 3)
            finally:
                release.set()
            self.cancel_paused(run, pending, checked=3)
            self.assertEqual(get.call_count, 3)

    def test_lower_counts_apply_immediately_and_cached_counts_never_refill(self):
        headers = [
            {"X-RateLimit-Limit": "900", "X-RateLimit-Remaining": "899"},
            {"X-RateLimit-Remaining": "1"},
            {"X-RateLimit-Remaining": "893", "Age": "7", "CF-Cache-Status": "HIT"},
        ]
        with mock.patch.object(profiles.requests.Session, "get", side_effect=[
                response(headers=h, success=True, value=51000, num_trade_ads=4) for h in headers]) as get:
            for uid in (1, 2, 3):
                with self.make() as run:
                    self.assertEqual(run.select([uid]), {str(uid)})
            self.assert_pauses([4])
            self.assertEqual(get.call_count, 3)

    def test_reset_uses_server_clock_and_age_without_assuming_a_window_length(self):
        now = [80.0]
        origin = 1800000000
        initial = {"Date": formatdate(origin, usegmt=True), "Age": "7",
                   "X-RateLimit-Remaining": "1", "X-RateLimit-Reset": str(origin + 101)}
        stale = {"X-RateLimit-Remaining": "899", "X-RateLimit-Reset": str(origin + 8),
                 "Date": formatdate(origin, usegmt=True), "CF-Cache-Status": "HIT"}
        with mock.patch.object(profiles.time, "monotonic", side_effect=lambda: now[0]), \
                mock.patch.object(profiles.requests.Session, "get", side_effect=[
                    response(headers=h, success=True, value=45000, num_trade_ads=1)
                    for h in (initial, stale, initial)]) as get:
            with self.make() as run:
                self.assertEqual(run.select([1, 2]), {"1", "2"})
            now[0] += 93
            with self.make() as run, ThreadPoolExecutor(1) as pool:
                pending = pool.submit(run.select, [3])
                try:
                    self.wait_for_pause(run)
                    self.assertEqual(run.waiting_seconds, 1)
                    self.assertEqual(get.call_count, 2)
                    now[0] += 1
                    self.assertEqual(pending.result(timeout=2), {"3"})
                finally:
                    self.stopping.set()
            self.assertEqual(get.call_count, 3)

    def test_retry_spends_a_slot_and_invalid_hints_cannot_replenish_it(self):
        with mock.patch.object(profiles.requests.Session, "get", side_effect=[
                response(headers={"X-RateLimit-Limit": "3", "X-RateLimit-Remaining": "899"},
                         success=True, value=45000, num_trade_ads=1),
                profiles.requests.Timeout(),
                response(headers={"X-RateLimit-Remaining":"nan", "X-RateLimit-Reset":"bad"},
                         success=True, value=45000, num_trade_ads=1)]) as get:
            with self.make() as run:
                self.assertEqual(run.select([1]), {"1"})
                self.assertEqual(run.select([2]), {"2"})
            self.assert_pauses([3])
            self.assertEqual(get.call_count, 3)

    def test_rolling_limit_across_groups_retries_and_preparations(self):
        starts = []
        def serve(*args, **kwargs):
            starts.append(clock.return_value)
            if len(starts) == 1:
                raise profiles.requests.Timeout()
            return response(headers={"X-RateLimit-Remaining": "800"}, success=True,
                            value=45000, num_trade_ads=1)
        with mock.patch.object(profiles.time, "monotonic", return_value=100) as clock, \
                mock.patch.object(profiles.requests.Session, "get", side_effect=serve):
            with self.make() as first:
                self.assertEqual(len(first.select(range(1, 10))), 9)
            clock.return_value = 110
            with self.make() as run, ThreadPoolExecutor(2) as pool:
                groups = [pool.submit(run.select, ids) for ids in (range(10, 35), range(30, 50))]
                try:
                    self.wait_for_pause(run, checked=28)
                    self.assertEqual(starts, [100] * 10 + [110] * 28)
                    self.assertEqual(run.waiting_seconds, 51)
                    self.assertEqual(run.select([1]), {"1"})  # cache hit while waiting
                    clock.return_value = 161
                    self.wait_for_pause(run, checked=39)
                    self.assertEqual(run.waiting_seconds, 10)
                    self.assertEqual(starts.count(161), 10)
                    clock.return_value = 171
                    self.assertEqual([len(job.result(timeout=2)) for job in groups], [25, 20])
                    self.assertEqual(starts.count(171), 2)
                    self.assertEqual(run.waiting_seconds, 0)
                    self.assertEqual((run.fetched, run.cached), (40, 1))
                finally:
                    self.stopping.set()

    def test_stop_during_rolling_window_does_not_dispatch(self):
        with mock.patch.object(profiles.time, "monotonic", return_value=100), \
                mock.patch.object(profiles.requests.Session, "get") as get:
            profiles._budget._completed.extend([99] * 38)
            self.assert_pauses([1])
            get.assert_not_called()

    def test_slow_dispatch_cannot_release_its_reservation_early(self):
        budget = profiles._budget
        with mock.patch.object(profiles.time, "monotonic", return_value=100) as clock:
            budget.acquire(lambda: None)
            clock.return_value = 102  # dispatch occurred later than admission
            budget.finish(response(headers={"X-RateLimit-Remaining": "800"}))
            for _ in range(37):
                budget.acquire(lambda: None)
                budget.finish(None)
            clock.return_value = 161
            def pause(until):
                self.assertEqual(until, 163)
                raise profiles.MetricsError("waiting")
            with self.assertRaisesRegex(profiles.MetricsError, "waiting"):
                budget.acquire(lambda: None, pause)
            clock.return_value = 163
            budget.acquire(lambda: None, self.fail)
            budget.finish(None)

    def test_wait_for_first_header_is_cancellable(self):
        stopping = threading.Event()
        waiting = threading.Event()
        def check():
            waiting.set()
            if stopping.is_set():
                raise profiles.MetricsError("stopped")
        budget = profiles._budget
        budget.acquire(lambda: None)
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(budget.acquire, check)
            try:
                self.assertTrue(waiting.wait(1))
                stopping.set()
                with self.assertRaisesRegex(profiles.MetricsError, "stopped"):
                    pending.result(timeout=1)
            finally:
                budget.finish(None)

    def test_all_values_including_unknown_pass_without_cache_or_network(self):
        self.filters = {"min_trade_ads": 0, "max_inventory_value": profiles.MAX_INTEGER,
                        "include_unknown_recipients": True}
        with mock.patch.object(profiles, "_read_cache", side_effect=AssertionError("cache")), \
                mock.patch.object(profiles.requests, "Session", side_effect=AssertionError("network")), \
                self.make() as run:
            self.assertEqual(run.select(["invalid", 1, 1, 2, 3], limit=2), {"1", "2"})
            self.assertTrue(run.excluded(3))
            self.assertEqual((run.checked, run.cached, run.fetched), (2, 0, 0))
        self.filters["include_unknown_recipients"] = False
        with mock.patch.object(profiles.RecipientProfiles, "_fetch", return_value=(50000, None)) as get, \
                self.make() as strict:
            self.assertEqual(strict.select([1]), set())
            get.assert_called_once_with("1")
