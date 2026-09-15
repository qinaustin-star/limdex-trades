"""iter_tradable_items raises on bad status instead of silent empty."""
import types
import unittest

from core.roblox_api import RobloxClient


class FakeResponse:
    def __init__(self, payload=None, status_code=400, text=""):
        self._payload = payload if payload is not None else {}
        self.status_code = status_code
        self.headers = {}
        self.text = text

    def json(self):
        return self._payload


def _client_with(response):
    c = object.__new__(RobloxClient)  # skip __init__ (does network CSRF fetch)
    c.roblox_session = types.SimpleNamespace(get=lambda url, headers=None, **kw: response)
    return c


class TestIterTradableItemsRaise(unittest.TestCase):
    def test_raises_runtime_error_on_401(self):
        c = _client_with(FakeResponse(status_code=401, text='{"message":"Unauthorized"}'))
        with self.assertRaises(RuntimeError) as cm:
            list(c.iter_tradable_items(1234567890))
        self.assertIn("401", str(cm.exception))
        self.assertIn("cookie", str(cm.exception).lower())

    def test_raises_on_500_too(self):
        c = _client_with(FakeResponse(status_code=500, text="oops"))
        with self.assertRaises(RuntimeError):
            list(c.iter_tradable_items(1))

    def test_flattens_real_nested_payload_shape(self):
        """Regression: v2 nests copies under items[].instances[]; each yielded
        record must BE one instance (gate was silently dropping everything)."""
        page = FakeResponse({
            "userId": 1234567890,
            "items": [
                {
                    "collectibleItemId": "item-1",
                    "itemTarget": {"itemType": "Asset", "targetId": "127238392608990"},
                    "itemName": "Void Spill",
                    "instances": [
                        {"collectibleItemInstanceId": "inst-1",
                         "itemTarget": {"itemType": "Asset", "targetId": "127238392608990"},
                         "itemName": "Void Spill", "serialNumber": None,
                         "isOnHold": False},
                        {"collectibleItemInstanceId": "inst-2",
                         "itemTarget": {"itemType": "Asset", "targetId": "127238392608990"},
                         "itemName": "Void Spill", "serialNumber": 7,
                         "isOnHold": True},
                    ],
                },
                {
                    "collectibleItemId": "item-2",
                    "instances": [],
                },
            ],
        }, status_code=200)
        c = object.__new__(RobloxClient)
        c.roblox_session = types.SimpleNamespace(get=lambda url, headers=None, **kw: page)
        items = list(c.iter_tradable_items(1234567890))
        self.assertEqual([i["collectibleItemInstanceId"] for i in items],
                         ["inst-1", "inst-2"])
        self.assertTrue(items[1]["isOnHold"])

    def test_yields_items_and_stops_on_exhausted_cursor(self):
        page1 = FakeResponse({"items": [{"instances": [{"a": 1}]}], "nextPageCursor": "CUR"}, status_code=200)
        page2 = FakeResponse({"items": [{"instances": [{"a": 2}]}], "nextPageCursor": None}, status_code=200)
        responses = [page1, page2]
        c = object.__new__(RobloxClient)
        c.roblox_session = types.SimpleNamespace(
            get=lambda url, headers=None, **kw: responses.pop(0))
        items = list(c.iter_tradable_items(7))
        self.assertEqual(items, [{"a": 1}, {"a": 2}])
        self.assertEqual(responses, [])


if __name__ == "__main__":
    unittest.main()
