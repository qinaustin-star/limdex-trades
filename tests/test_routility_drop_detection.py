import tempfile
import unittest
from unittest.mock import patch

from core.config import _upgrade_loaded
from core.pricing import make_snapshot
from finders import drop_detection as dd
from finders.upgrade_finder import build_source_pool


class RoutilityDropDetectionTests(unittest.TestCase):
    def test_rap_fallback_is_not_mistaken_for_an_assigned_value_drop(self):
        catalog = {"items": {"1": {"name": "RAP only", "value": None, "rap": 3500}}}
        snapshot = make_snapshot("routility_value", {}, catalog, {}, now=1)
        pool = build_source_pool({}, snapshot, catalog["items"])
        with tempfile.TemporaryDirectory() as data, \
                patch.object(dd, "data_dir", return_value=data), \
                patch.object(dd, "fetch_best_prices", return_value={1: 50}):
            result = dd.apply_drop_detection(
                pool, {"enabled": True, "max_value_threshold": 5000,
                       "price_ranges": {"0-5000": 0}}, set())
        self.assertIn(1, result)

    def test_coverage_requires_assigned_value_and_never_creates_a_tier(self):
        self.assertFalse(dd.has_routility_values({"1": {"rap": 25000, "usd": 125}}))
        self.assertTrue(dd.has_routility_values({"1": {"value": 25000}}))
        self.assertEqual(dd.get_previous_value_tier(26000), 24000)

    def test_no_valid_assignments_does_not_imply_coverage(self):
        rows = {str(i): {"value": v, "rap": 5000} for i, v in
                enumerate([False, "bad", "NaN", "Infinity", 0, None, -1, 3.4])}
        available = dd.has_routility_values(rows)
        self.assertFalse(available)
        status = {}
        with tempfile.TemporaryDirectory() as data, \
                patch.object(dd, "data_dir", return_value=data), \
                patch.object(dd, "fetch_best_prices", side_effect=AssertionError):
            dd.apply_drop_detection({}, {"enabled": True, "price_ranges": {"0-5000": 50}},
                                    set(), status, assigned_values_available=available)
        self.assertEqual(status["state"], "incomplete")

    def test_config_blocks_are_independent(self):
        cfg = _upgrade_loaded({})
        previous = dict(cfg["drop_detection"])
        cfg["routility_drop_detection"]["price_ranges"]["0-5000"] = 75
        self.assertEqual(cfg["drop_detection"], previous)
