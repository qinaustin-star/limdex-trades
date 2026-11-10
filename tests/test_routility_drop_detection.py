import tempfile
import unittest
from unittest.mock import patch

from core.config import _upgrade_loaded
from finders import drop_detection as dd


class RoutilityDropDetectionTests(unittest.TestCase):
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
