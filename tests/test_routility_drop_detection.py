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
                patch.object(dd, "ensure_values_file", side_effect=AssertionError("legacy tiers used")):
            result = dd.apply_drop_detection(
                item, {"enabled": True, "max_value_threshold": 200,
                       "price_ranges": {"0-200": 0}}, set(), value_tiers=[100])
        self.assertEqual(result, {})

    def test_config_blocks_are_independent(self):
        cfg = _upgrade_loaded({})
        previous = dict(cfg["drop_detection"])
        cfg["routility_drop_detection"]["price_ranges"]["0-5000"] = 75
        self.assertEqual(cfg["drop_detection"], previous)
