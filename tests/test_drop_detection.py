"""Tests for finders.drop_detection (pure logic + apply flow with fakes)."""

import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from finders import drop_detection as dd


class StableTmpTestCase(unittest.TestCase):
    """ONE stable tmp dir per test (todo 2 lesson: fresh mkdtemp per call breaks
    module-level data_dir lookups)."""

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="dd_test_")
        patcher = mock.patch.object(dd, "data_dir", lambda: self._tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)


class TestTierHelpers(unittest.TestCase):
    def test_fixed_tiers_include_unoccupied_levels_and_exclude_one_offs(self):
        self.assertIsNone(dd.get_previous_value_tier(3000))
        self.assertEqual(dd.get_previous_value_tier(3001), 3000)
        self.assertEqual(dd.get_previous_value_tier(10000), 9000)
        self.assertEqual(dd.get_previous_value_tier(25000), 24000)
        self.assertEqual(dd.get_previous_value_tier(26000), 24000)
        self.assertEqual(dd.get_previous_value_tier(42000), 40000)
        self.assertEqual(dd.get_previous_value_tier(100000), 95000)

    def test_price_range_key(self):
        self.assertEqual(dd.parse_price_range_key("5001-20000"), (5001, 20000))
        with self.assertRaises(ValueError):
            dd.parse_price_range_key("bogus")

    def test_tolerance_ranges_and_threshold(self):
        ranges = {"0-5000": 50, "5001-20000": 100}
        self.assertEqual(dd.get_tolerance_for_value(3000, ranges, 100_000), 50)
        self.assertEqual(dd.get_tolerance_for_value(20000, ranges, 100_000), 100)
        self.assertIsNone(dd.get_tolerance_for_value(20001, ranges, 100_000))
        # Above max threshold -> no check
        self.assertIsNone(dd.get_tolerance_for_value(3000, ranges, 2000))


class TestIsDropCandidate(unittest.TestCase):
    def test_check1_both_below(self):
        flagged, _, cat = dd.is_drop_candidate(rap=900, best_price=900, prev_tier=1000, tolerance=50)
        self.assertTrue(flagged)
        self.assertEqual(cat, "both")

    def test_check2_rap_ok_best_price_far_below(self):
        flagged, _, cat = dd.is_drop_candidate(rap=1000, best_price=900, prev_tier=1000, tolerance=50)
        self.assertTrue(flagged)
        self.assertEqual(cat, "best_price")

    def test_check2_within_tolerance_passes(self):
        flagged, _, cat = dd.is_drop_candidate(rap=1000, best_price=960, prev_tier=1000, tolerance=50)
        self.assertFalse(flagged)

    def test_check3_best_price_ok_rap_far_below(self):
        flagged, _, cat = dd.is_drop_candidate(rap=900, best_price=1000, prev_tier=1000, tolerance=50)
        self.assertTrue(flagged)
        self.assertEqual(cat, "rap")


class TestApplyDropDetection(StableTmpTestCase):
    def _cfg(self):
        return {
            "enabled": True,
            "drop_whitelist": [],
            "max_value_threshold": 100_000,
            "price_ranges": {"0-5000": 50, "5001-20000": 100},
            "log_file": "dropped_items.txt",
        }

    def _run(self, items, already=frozenset(), prices=None):
        if prices is None:
            prices = {1: 400, 2: 400, 3: 400}
        with mock.patch.object(dd, "fetch_best_prices", return_value=prices):
            return dd.apply_drop_detection(items, self._cfg(), set(already))

    def test_disabled_returns_untouched(self):
        items = {1: {"name": "X", "value": 3500, "rap": 100}}
        cfg = self._cfg()
        cfg["enabled"] = False
        self.assertEqual(dd.apply_drop_detection(items, cfg, set()), items)

    def test_three_branch_drops(self):
        items = {
            1: {"name": "Both", "value": 3500, "rap": 900, "is_valued": True},
            2: {"name": "BP", "value": 3500, "rap": 5000, "is_valued": True},
            3: {"name": "RAP", "value": 3500, "rap": 10, "is_valued": True},
        }
        with mock.patch.object(dd, "fetch_best_prices", return_value={1: 400, 2: 400, 3: 5000}):
            passed = dd.apply_drop_detection(items, self._cfg(), set())
        self.assertNotIn(1, passed)   # both
        self.assertNotIn(2, passed)   # best_price
        self.assertNotIn(3, passed)   # rap (bp 5000 >= 3000, rap 10 < 2950)
        log = open(os.path.join(self._tmp, "dropped_items.txt"), encoding="utf-8").read()
        self.assertIn("Both", log)
        self.assertIn("BP", log)
        self.assertIn("RAP", log)

    def test_projected_special_case_no_tolerance(self):
        items = {
            7: {"name": "Proj", "value": 3500, "rap": 99999, "is_projected": True, "is_valued": True},
        }
        # bp 400 < prev_tier 3000 -> dropped even though RAP huge and within-tolerance logic ignored
        passed = self._run(items, prices={7: 400})
        self.assertNotIn(7, passed)

    def test_projected_kept_when_bp_ok(self):
        items = {
            7: {"name": "ProjOK", "value": 3500, "rap": 10, "is_projected": True, "is_valued": True},
        }
        with mock.patch.object(dd, "fetch_best_prices", return_value={7: 5000}):
            passed = dd.apply_drop_detection(items, self._cfg(), set())
        self.assertIn(7, passed)

    def test_unvalued_skipped(self):
        items = {9: {"name": "Unvalued", "value": 3500, "rap": 5, "is_valued": False}}
        passed = self._run(items)
        self.assertIn(9, passed)

    def test_already_blacklisted_not_double_logged(self):
        items = {1: {"name": "Bl", "value": 3500, "rap": 1, "is_valued": True}}
        passed = self._run(items, already={1})
        self.assertIn(1, passed)
        log = open(os.path.join(self._tmp, "dropped_items.txt"), encoding="utf-8").read()
        self.assertEqual(log, "")

    def test_above_threshold_kept(self):
        items = {5: {"name": "Big", "value": 500_000, "rap": 1, "is_valued": True}}
        # Source fetches best prices up-front for all items; above-threshold
        # items are then skipped inside the loop regardless of price data.
        passed = self._run(items, prices={5: 1})
        self.assertIn(5, passed)


class TestBestPricesSessionCache(unittest.TestCase):
    def setUp(self):
        self._orig = (dd._best_prices_cache, dd._best_prices_ts)
        dd._best_prices_cache = None

    def tearDown(self):
        (dd._best_prices_cache, dd._best_prices_ts) = self._orig

    def test_fetched_once_then_cached_for_session(self):
        inner = mock.Mock(return_value={1: 400})
        with mock.patch.object(dd, "fetch_catalog_best_prices", side_effect=inner):
            first = dd.fetch_best_prices()
            second = dd.fetch_best_prices()
        self.assertEqual(inner.call_count, 1)   # network hit once per process
        self.assertIs(second, first)

    def test_failed_fetch_is_not_cached(self):
        with mock.patch.object(dd, "fetch_catalog_best_prices",
                               side_effect=RuntimeError("down")):
            self.assertIsNone(dd.fetch_best_prices())
            self.assertIsNone(dd._best_prices_cache)


class TestApplyDropDetectionStatus(StableTmpTestCase):
    """BF-13: caller-owned per-call status dict; last_* globals stay legacy."""

    def setUp(self):
        super().setUp()
        self._orig_cache = (dd._best_prices_cache, dd._best_prices_ts)
        dd._best_prices_cache = None
        dd._best_prices_ts = 0.0
        self._orig_skip = dd.last_skip_reason
        dd.last_skip_reason = None

    def tearDown(self):
        dd._best_prices_cache, dd._best_prices_ts = self._orig_cache
        dd.last_skip_reason = self._orig_skip

    def _cfg(self, **over):
        c = {"enabled": True, "drop_whitelist": [],
             "max_value_threshold": 100_000,
             "price_ranges": {"0-5000": 50, "5001-20000": 100},
             "log_file": "dropped_items.txt"}
        c.update(over)
        return c

    @staticmethod
    def _item(i, value=3500, rap=5000, **over):
        d = {"name": f"I{i}", "value": value, "rap": rap,
             "is_valued": True, "is_projected": False}
        d.update(over)
        return d

    def test_disabled_populates_disabled_status(self):
        status = {}
        items = {1: self._item(1)}
        out = dd.apply_drop_detection(items, self._cfg(enabled=False), set(),
                                      status=status)
        self.assertIs(out, items)
        self.assertEqual(status["state"], "disabled")
        self.assertIsNone(status["reason"])
        self.assertIsNone(status["best_prices_fetched_at"])
        self.assertEqual(status["eligible_count"], 0)
        self.assertEqual(status["checked_count"], 0)
        self.assertEqual(status["missing_best_price_count"], 0)

    def test_status_optional_when_omitted(self):
        with mock.patch.object(dd, "fetch_best_prices", return_value={1: 3000}):
            out = dd.apply_drop_detection({1: self._item(1)}, self._cfg(), set())
        self.assertIn(1, out)

    def test_builtin_tiers_match_previous_defaults_without_seeding_files(self):
        legacy = Path(__file__).resolve().parents[1] / "resources" / "Values.txt"
        self.assertEqual(tuple(map(int, legacy.read_text().split(","))), dd.DEFAULT_VALUE_TIERS)
        self.assertEqual(len(dd.DEFAULT_VALUE_TIERS), 41)
        status = {}
        items = {1: self._item(1, value=42000, rap=39000)}
        cfg = self._cfg(price_ranges={"0-100000": 200})
        with mock.patch.object(dd, "fetch_best_prices", return_value={1: 39000}):
            out = dd.apply_drop_detection(items, cfg, set(), status=status)
        self.assertEqual(out, {})
        self.assertEqual(status["state"], "applied")
        self.assertFalse((Path(self._tmp) / "Values.txt").exists())

    def test_old_values_files_have_no_effect_and_are_never_changed(self):
        path = Path(self._tmp) / "Values.txt"
        items = {1: self._item(1, value=42000, rap=39000),
                 2: self._item(2, value=26000, rap=24500)}
        cfg = self._cfg(price_ranges={"0-100000": 200})
        for contents in (b"24000,25000,26000,38000,42000", b"garbage"):
            path.write_bytes(contents)
            with mock.patch.object(dd, "fetch_best_prices", return_value={1: 39000, 2: 24500}):
                self.assertEqual(set(dd.apply_drop_detection(items, cfg, set())), {2})
            self.assertEqual(path.read_bytes(), contents)

    def test_default_ceiling_includes_100k_and_skips_higher(self):
        items = {1: self._item(1, value=100000, rap=94000),
                 2: self._item(2, value=100001, rap=94000)}
        cfg = {"enabled": True, "price_ranges": {"0-150000": 200}}
        with mock.patch.object(dd, "fetch_best_prices", return_value={1: 94000, 2: 94000}):
            self.assertEqual(set(dd.apply_drop_detection(items, cfg, set())), {2})

    def test_excluded_assets_and_bundles_are_kept_even_when_projected(self):
        items = {i: self._item(i, rap=100, is_projected=True)
                 for i in (1, 2, 158380697314856)}
        cfg = self._cfg(drop_whitelist=[1, "158380697314856", "1"])
        status = {}
        with mock.patch.object(dd, "fetch_best_prices", return_value={i: 1 for i in items}):
            kept = dd.apply_drop_detection(items, cfg, set(), status=status)
        self.assertEqual(set(kept), {1, 158380697314856})
        self.assertEqual(status["eligible_count"], 1)

    def test_fetch_none_failed_failopen(self):
        status = {}
        items = {1: self._item(1)}
        with mock.patch.object(dd, "fetch_best_prices", return_value=None):
            out = dd.apply_drop_detection(items, self._cfg(), set(), status=status)
        self.assertIs(out, items)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["reason"], "best-price fetch failed")
        self.assertIsNone(status["best_prices_fetched_at"])

    def test_no_price_ranges_incomplete(self):
        status = {}
        items = {1: self._item(1)}
        out = dd.apply_drop_detection(items, self._cfg(price_ranges={}), set(),
                                      status=status)
        self.assertIs(out, items)
        self.assertEqual(status["state"], "incomplete")
        self.assertEqual(status["reason"], "no price_ranges in config")

    def test_empty_price_map_incomplete_and_cached(self):
        inner = mock.Mock(return_value={})
        s1, s2 = {}, {}
        items = {1: self._item(1)}
        with mock.patch.object(dd, "fetch_catalog_best_prices", side_effect=inner):
            out1 = dd.apply_drop_detection(items, self._cfg(), set(), status=s1)
            dd.apply_drop_detection(items, self._cfg(), set(), status=s2)
        self.assertEqual(out1, items)
        self.assertEqual(inner.call_count, 1)
        self.assertEqual(dd._best_prices_cache, {})
        for s in (s1, s2):
            self.assertEqual(s["state"], "incomplete")
            self.assertIn("empty", s["reason"].lower())
            self.assertEqual(s["eligible_count"], 1)
            self.assertEqual(s["checked_count"], 0)
            self.assertEqual(s["missing_best_price_count"], 1)

    def test_mixed_skip_categories_not_counted_eligible(self):
        items = {
            1: self._item(1),
            2: self._item(2),
            3: self._item(3),
            4: self._item(4),
            5: self._item(5, is_valued=False),
            6: self._item(6, value=500_000),
            7: self._item(7, value=50_000),
            8: self._item(8, value=500),
        }
        status = {}
        cfg = self._cfg(drop_whitelist=[4])
        with mock.patch.object(dd, "fetch_best_prices", return_value={1: 3000}):
            out = dd.apply_drop_detection(items, cfg, {3}, status=status)
        self.assertEqual(status["eligible_count"], 2)
        self.assertEqual(status["checked_count"], 1)
        self.assertEqual(status["missing_best_price_count"], 1)
        self.assertEqual(status["state"], "incomplete")
        self.assertIn("missing", status["reason"].lower())
        self.assertEqual(set(out), set(items))

    def test_all_priced_applied_normal_filtering(self):
        items = {
            1: self._item(1, rap=5000),
            2: self._item(2, rap=10),
        }
        status = {}
        prices = {1: 3000, 2: 400}
        with mock.patch.object(dd, "fetch_best_prices", return_value=prices):
            out = dd.apply_drop_detection(items, self._cfg(), set(), status=status)
        self.assertEqual(status["state"], "applied")
        self.assertIsNone(status["reason"])
        self.assertEqual(status["eligible_count"], 2)
        self.assertEqual(status["checked_count"], 2)
        self.assertEqual(status["missing_best_price_count"], 0)
        self.assertIn(1, out)
        self.assertNotIn(2, out)

    def test_status_records_best_price_snapshot_ts(self):
        dd._best_prices_ts = 777.0
        status = {}
        with mock.patch.object(dd, "fetch_best_prices", return_value={1: 3000}):
            dd.apply_drop_detection({1: self._item(1)}, self._cfg(), set(),
                                    status=status)
        self.assertEqual(status["best_prices_fetched_at"], 777.0)

    def test_status_reason_is_local_not_global(self):
        dd.last_skip_reason = "could not load value tiers (earlier generation)"

        def poison(msg):
            dd.last_skip_reason = "could not load value tiers (earlier generation)"

        status = {}
        with mock.patch.object(dd, "log", side_effect=poison), \
             mock.patch.object(dd, "fetch_best_prices", return_value=None):
            dd.apply_drop_detection({1: self._item(1)}, self._cfg(), set(),
                                    status=status)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["reason"], "best-price fetch failed")

    def test_statuses_independent_across_calls(self):
        s1, s2, s3 = {}, {}, {}
        items = {1: self._item(1)}
        with mock.patch.object(dd, "fetch_best_prices", return_value=None):
            dd.apply_drop_detection(items, self._cfg(), set(), status=s1)
        self.assertEqual(s1["state"], "failed")
        dd.apply_drop_detection(items, self._cfg(enabled=False), set(), status=s2)
        self.assertEqual(s2["state"], "disabled")
        self.assertEqual(s1["state"], "failed")
        with mock.patch.object(dd, "fetch_best_prices", return_value={1: 3000}):
            dd.apply_drop_detection(items, self._cfg(), set(), status=s3)
        self.assertEqual(s3["state"], "applied")
        self.assertEqual(s1["state"], "failed")
        self.assertEqual(s2["state"], "disabled")

    def test_failed_fetch_retries_not_cached(self):
        inner = mock.Mock(side_effect=RuntimeError("down"))
        s1, s2 = {}, {}
        with mock.patch.object(dd, "fetch_catalog_best_prices", side_effect=inner):
            dd.apply_drop_detection({1: self._item(1)}, self._cfg(), set(), status=s1)
            dd.apply_drop_detection({1: self._item(1)}, self._cfg(), set(), status=s2)
        self.assertEqual(inner.call_count, 2)
        self.assertIsNone(dd._best_prices_cache)
        self.assertEqual(s1["state"], "failed")
        self.assertEqual(s2["state"], "failed")

    def test_snapshot_ts_stable_across_cached_applies(self):
        inner = mock.Mock(return_value={1: 3000})
        s1, s2 = {}, {}
        with mock.patch.object(dd, "fetch_catalog_best_prices", side_effect=inner):
            dd.apply_drop_detection({1: self._item(1)}, self._cfg(), set(), status=s1)
            dd.apply_drop_detection({1: self._item(1)}, self._cfg(), set(), status=s2)
        self.assertEqual(inner.call_count, 1)
        self.assertIsNotNone(s1["best_prices_fetched_at"])
        self.assertEqual(s1["best_prices_fetched_at"],
                         s2["best_prices_fetched_at"])
        self.assertEqual(s1["state"], "applied")
        self.assertEqual(s2["state"], "applied")


if __name__ == "__main__":
    unittest.main()
