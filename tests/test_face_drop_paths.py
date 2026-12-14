import unittest
import tempfile
import json
from core import catalog_prices
from unittest import mock

from finders import drop_detection as dd


class FaceDropPathTests(unittest.TestCase):
    def test_public_catalog_reader_feeds_canonical_ids_to_detector(self):
        row = ['Fixture face', 1, 400, 10000, -1, 400]
        response = mock.Mock()
        response.text = '<script>var item_details = ' + json.dumps({
            '1:102617707': row, '2:504989506044': row}) + ';</script>'
        session = mock.MagicMock()
        session.__enter__.return_value = session
        session.get.return_value = response
        with mock.patch.object(catalog_prices.requests, 'Session', return_value=session):
            prices = catalog_prices.fetch_catalog_best_prices()
        self.assertEqual(prices, {102617707: 400, 504989506044: 400})
        items = {item_id: {
            "name": "Fixture face", "value": 10000, "rap": 400,
            "is_valued": True,
        } for item_id in prices}
        cfg = {
            "enabled": True, "drop_whitelist": [],
            "price_ranges": {"0-20000": 100},
            "max_value_threshold": 100000, "log_file": "fixture.txt",
        }
        status = {}
        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(dd, "data_dir", return_value=temp), \
             mock.patch.object(dd, "fetch_best_prices", return_value=prices):
            kept = dd.apply_drop_detection(
                items, cfg, set(), status, value_tiers=[5000, 10000])
        self.assertEqual(kept, {})
        self.assertEqual(status["checked_count"], 2)

    def test_asset_and_bundle_keys_reach_detector_as_canonical_ids(self):
        html = '<script>var item_details = ' + json.dumps({
            '1:102617707': ['Face', 1, 0, 0, 0, 400],
            '2:504989506044': ['Face bundle', 1, 0, 0, 0, 400],
        }) + ';</script>'
        prices = catalog_prices.parse_catalog_best_prices(html)
        self.assertEqual(prices, {102617707: 400, 504989506044: 400})
        items = {item_id: {
            "name": "Fixture face", "value": 10000, "rap": 400,
            "is_valued": True,
        } for item_id in prices}
        cfg = {
            "enabled": True, "drop_whitelist": [],
            "price_ranges": {"0-20000": 100},
            "max_value_threshold": 100000, "log_file": "fixture.txt",
        }
        status = {}
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(dd, "data_dir", return_value=temp), \
                 mock.patch.object(dd, "fetch_best_prices", return_value=prices):
                kept = dd.apply_drop_detection(
                    items, cfg, set(), status, value_tiers=[5000, 10000])
        self.assertEqual(kept, {})
        self.assertEqual(status["checked_count"], 2)
        self.assertEqual(status["missing_best_price_count"], 0)

    def test_rap_only_candidate_remains_eligible_for_preservation(self):
        items = {504989506044: {
            "name": "RAP only face", "value": 10000, "rap": 400,
            "is_valued": False,
        }}
        cfg = {
            "enabled": True, "drop_whitelist": [],
            "price_ranges": {"0-20000": 100},
            "max_value_threshold": 100000, "log_file": "fixture.txt",
        }
        status = {}
        with mock.patch.object(dd, "fetch_best_prices", return_value={504989506044: 400}):
            result = dd.apply_drop_detection(
                items, cfg, set(), status, value_tiers=[5000, 10000])
        self.assertIn(504989506044, result)
        self.assertEqual(status["checked_count"], 0)


if __name__ == "__main__":
    unittest.main()
