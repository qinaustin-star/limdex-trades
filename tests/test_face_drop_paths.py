import unittest
import tempfile
from types import SimpleNamespace
from unittest import mock

from finders import drop_detection as dd


class FaceDropPathTests(unittest.TestCase):
    def test_actual_vendored_parser_feeds_canonical_ids_to_detector(self):
        class Response:
            status = 200

            async def text(self):
                row = ["Fixture face", 1, 400, 10000, -1, 400, 0, 1, 0, 1,
                       0, 10, 0, 0, 0, "FACE", 10000, 2, 1, 0, 0, 0, 0, ""]
                import json
                payload = {"1:102617707": row, "2:504989506044": row}
                return "<script>var item_details = " + json.dumps(payload) + ";</script>"

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class Session:
            def get(self, _url):
                return Response()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        with mock.patch("rolimons.aiohttp.ClientSession", side_effect=Session):
            prices = dd.asyncio.run(dd._fetch_best_prices_async())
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
        async def catalog():
            return {
                "1:102617707": SimpleNamespace(best_price=400),
                "2:504989506044": SimpleNamespace(best_price=400),
            }

        with mock.patch("rolimons.generic_item_info", side_effect=catalog):
            prices = dd.asyncio.run(dd._fetch_best_prices_async())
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
