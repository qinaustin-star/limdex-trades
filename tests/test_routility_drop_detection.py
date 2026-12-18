import tempfile
import unittest
from unittest.mock import patch

from core.config import _upgrade_loaded
from core.pricing import make_snapshot
from finders import drop_detection as dd
from finders.upgrade_finder import build_source_pool


class RoutilityDropDetectionTests(unittest.TestCase):
    def test_rap_fallback_is_not_mistaken_for_an_assigned_value_drop(self):
        catalog = {"items": {"1": {"name": "RAP only", "value": None, "rap": 120}}}
        snapshot = make_snapshot("routility_value", {}, catalog, {}, now=1)
        pool = build_source_pool({}, snapshot, catalog["items"])
        with tempfile.TemporaryDirectory() as data, \
                patch.object(dd, "data_dir", return_value=data), \
                patch.object(dd, "fetch_best_prices", return_value={1: 50}):
            result = dd.apply_drop_detection(
                pool, {"enabled": True, "max_value_threshold": 200,
                       "price_ranges": {"0-200": 0}}, set(), value_tiers=[100])
        self.assertIn(1, result)

    def test_explicit_tiers_bypass_legacy_values_file(self):
        item = {1: {"value": 120, "rap": 50, "name": "A", "is_valued": True}}
        with tempfile.TemporaryDirectory() as data, \
                patch.object(dd, "data_dir", return_value=data), \
                patch.object(dd, "fetch_best_prices", return_value={1: 50}), \
                patch.object(dd, "rolimons_value_tiers", side_effect=AssertionError("legacy tiers used")):
            result = dd.apply_drop_detection(
                item, {"enabled": True, "max_value_threshold": 200,
                       "price_ranges": {"0-200": 0}}, set(), value_tiers=[100])
        self.assertEqual(result, {})

    def test_sparse_feed_keeps_unoccupied_levels_and_adds_valid_assignments(self):
        rows = {"a": {"value": 38000}, "b": {"value": "42000", "rap": 41000},
                "c": {"value": 25000, "usd": 40001}, "d": {"value": None, "rap": 40500}}
        tiers = dd.routility_value_tiers(rows)
        self.assertEqual(dd.get_previous_value_tier(42000, tiers), 40000)
        self.assertEqual(dd.get_previous_value_tier(26000, tiers), 25000)
        self.assertEqual(dd.get_previous_value_tier(12000, tiers), 11000)
        self.assertEqual(dd.get_previous_value_tier(3500, tiers), 3000)

    def test_no_valid_assignments_does_not_imply_coverage(self):
        rows = {str(i): {"value": v, "rap": 5000} for i, v in
                enumerate([False, "bad", "NaN", "Infinity", 0, None, -1, 3.4])}
        tiers = dd.routility_value_tiers(rows)
        self.assertEqual(tiers, [])
        status = {}
        with tempfile.TemporaryDirectory() as data, \
                patch.object(dd, "data_dir", return_value=data), \
                patch.object(dd, "fetch_best_prices", side_effect=AssertionError):
            dd.apply_drop_detection({}, {"enabled": True, "price_ranges": {"0-5000": 50}},
                                    set(), status, value_tiers=tiers)
        self.assertEqual(status["state"], "incomplete")

    def test_config_blocks_are_independent(self):
        cfg = _upgrade_loaded({})
        previous = dict(cfg["drop_detection"])
        cfg["routility_drop_detection"]["price_ranges"]["0-5000"] = 75
        self.assertEqual(cfg["drop_detection"], previous)
