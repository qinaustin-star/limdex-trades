'''Parity tests for core.roblox_api pure helpers (no network).'''

import json
import unittest

from core import roblox_api
from core.roblox_api import RobloxClient


class FakeResponse:
    def __init__(self, payload=None, status_code=400, headers=None, text=''):
        self._payload = payload if payload is not None else {}
        self.status_code = status_code
        self.headers = headers or {}
        self.text = text

    def json(self):
        return self._payload




class TestThumbnailsBundleRouting(unittest.TestCase):
    """fetch_thumbnails routes bundle ids to the dedicated bundles endpoint
    (the /assets route returns nothing for bundles) - Rolimons App parity."""

    def _client(self):
        return RobloxClient(roblox_cookie="x")

    def _stub_get(self, client, calls):
        def fake_get(url):
            calls.append(url)
            return FakeResponse({"data": [
                {"state": "Completed", "targetId": 939596,
                 "imageUrl": "http://x/b.png"},
                {"state": "Completed", "targetId": 101,
                 "imageUrl": "http://x/a.png"},
            ]})
        client._thumbnail_get = fake_get

    def test_assets_stay_on_assets_route(self):
        c = self._client()
        calls = []
        self._stub_get(c, calls)
        out = c.fetch_thumbnails(["101"])
        self.assertEqual(out.get("101"), "http://x/a.png")
        self.assertEqual(len(calls), 1)
        self.assertIn("/v1/assets?assetIds=101", calls[0])

    def test_bundles_routed_to_bundles_route(self):
        c = self._client()
        calls = []
        self._stub_get(c, calls)
        out = c.fetch_thumbnails(["101", 939596], bundle_ids=[939596])
        self.assertEqual(out.get("939596"), "http://x/b.png")
        self.assertEqual(len(calls), 2)
        self.assertIn("/v1/assets?assetIds=101", calls[0])
        self.assertIn("/v1/bundles/thumbnails?", calls[1])
        self.assertIn("bundleIds=939596", calls[1])


class TestParseTradeErrors(unittest.TestCase):
    def test_privacy(self):
        r = FakeResponse({'errors': [{'code': 22, 'message': 'PrivacySettings'}]})
        self.assertEqual(RobloxClient._parse_trade_errors(r), 'PRIVACY')

    def test_on_hold(self):
        r = FakeResponse({'errors': [{'code': 24, 'message': 'Items are On Hold'}]})
        self.assertEqual(RobloxClient._parse_trade_errors(r), 'ON_HOLD')

    def test_trade_limit(self):
        r = FakeResponse({'errors': [{'code': 14, 'message': 'Too Many Trade Requests'}]})
        self.assertEqual(RobloxClient._parse_trade_errors(r), 'TRADE_LIMIT')

    def test_unknown_message_passthrough(self):
        r = FakeResponse({'errors': [{'code': 99, 'message': 'Something Else'}]})
        self.assertEqual(RobloxClient._parse_trade_errors(r), 'Something Else [code 99]')

    def test_no_errors(self):
        self.assertIsNone(RobloxClient._parse_trade_errors(FakeResponse({})))

    def test_bad_json(self):
        class Bad:
            status_code = 500
            text = ''
            def json(self):
                raise ValueError('nope')
        self.assertIsNone(RobloxClient._parse_trade_errors(Bad()))


class TestExtractTradeId(unittest.TestCase):
    def test_present(self):
        self.assertEqual(RobloxClient._extract_trade_id(FakeResponse({'tradeId': 42})), 42)

    def test_missing(self):
        self.assertIsNone(RobloxClient._extract_trade_id(FakeResponse({})))


class TestBcCopiesParsing(unittest.TestCase):
    def test_parse_valid(self):
        html = '<script>var bc_copies_data = {"owner_ids": [1,2], "num_bc_copies": 2};</script>'
        parsed = RobloxClient._parse_bc_copies_data_from_html(html)
        self.assertEqual(parsed['num_bc_copies'], 2)

    def test_parse_let_declaration(self):
        html = 'let bc_copies_data = {"a": 1};'
        self.assertEqual(RobloxClient._parse_bc_copies_data_from_html(html)['a'], 1)

    def test_no_match_returns_none(self):
        self.assertIsNone(RobloxClient._parse_bc_copies_data_from_html('<html>nothing</html>'))

    def test_invalid_json_returns_none(self):
        html = 'var bc_copies_data = {broken};'
        self.assertIsNone(RobloxClient._parse_bc_copies_data_from_html(html))


class TestSafeGetIndexed(unittest.TestCase):
    def test_in_range(self):
        self.assertEqual(RobloxClient._safe_get_indexed(['a', 'b'], 1, 'x'), 'b')

    def test_out_of_range(self):
        self.assertEqual(RobloxClient._safe_get_indexed(['a'], 5, 'x'), 'x')

    def test_none_values(self):
        self.assertEqual(RobloxClient._safe_get_indexed(None, 0, 'd'), 'd')


if __name__ == '__main__':
    unittest.main()
