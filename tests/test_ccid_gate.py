"""Tests for gate.ccid_gate (fake client, no network)."""

import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from core import state
from gate import ccid_gate


class _FakeClient:
    def __init__(self, raw_items, details, thumbs=None):
        self._raw = raw_items
        self._details = details
        self._thumbs = thumbs or {}

    def iter_tradable_items(self, user_id):
        yield from self._raw

    def fetch_rolimons_item_details(self):
        return self._details

    def fetch_thumbnails(self, asset_ids, bundle_ids=None):
        self.requested_ids = list(asset_ids)
        self.requested_bundles = list(bundle_ids or [])
        return self._thumbs


_RAW = [
    {
        "collectibleItemInstanceId": "ccid-a",
        "itemTarget": {"itemType": "Asset", "targetId": "101"},
        "itemName": "Fedora",
        "serialNumber": 3,
        "isOnHold": True,
    },
    {
        "collectibleItemInstanceId": "ccid-b",
        "itemTarget": {"itemType": "Asset", "targetId": "102"},
        "itemName": None,
        "serialNumber": None,
        "isOnHold": False,
    },
    {
        "collectibleItemInstanceId": "ccid-c",
        "itemTarget": {"itemType": "Asset", "targetId": 103},
        "itemName": "",
        "serialNumber": 9,
        "isOnHold": False,
    },
]

_DETAILS = {
    "101": ["Fedora", "FED", 1100, 1200],
    "102": ["Chroma", "CHA", 5000, 6000],
}


class StableTmpTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="gate_test_")
        ccid_gate._load_memo = (None, None)
        patcher = mock.patch.object(state, "data_dir", lambda: self._tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)


class TestFetchInstances(StableTmpTestCase):
    def test_maps_fields_and_enriches(self):
        client = _FakeClient(_RAW, _DETAILS, thumbs={"101": "https://x/f.png"})
        inst = ccid_gate.fetch_instances(client, user_id=0)

        self.assertEqual(len(inst), 3)
        a = inst[0]
        self.assertEqual(a["ccid"], "ccid-a")
        self.assertEqual(a["asset_id"], "101")    # real payload targetIds are strings
        self.assertEqual(a["name"], "Fedora")
        self.assertEqual(a["serial_number"], 3)
        self.assertTrue(a["is_on_hold"])
        self.assertEqual(a["rap"], 1100)
        self.assertEqual(a["value"], 1200)
        self.assertEqual(a["effective_value"], 1200)
        self.assertFalse(a["is_rap_only"])
        self.assertEqual(a["image_url"], "https://x/f.png")

        b = inst[1]
        self.assertEqual(b["name"], "Chroma")     # itemName null -> rolimons fallback
        self.assertFalse(b["is_on_hold"])

        c = inst[2]
        self.assertEqual(c["name"], "ID:103")     # no name anywhere
        self.assertIsNone(c["rap"])               # not in details
        self.assertIsNone(c["value"])
        self.assertIsNone(c["effective_value"])
        self.assertFalse(c["is_rap_only"])
        self.assertEqual(c["image_url"], "")      # thumbnail miss -> empty string

        # thumbnails requested once per instance; ids passed through as-is
        self.assertEqual(client.requested_ids, ["101", "102", 103])

    def test_rap_only_item_gets_effective_value_and_flag(self):
        raw = [
            {"collectibleItemInstanceId": "ccid-r",
             "itemTarget": {"targetId": "104"}, "itemName": "RapOnly"},
            {"collectibleItemInstanceId": "ccid-v",
             "itemTarget": {"targetId": "101"}, "itemName": "Fedora"},
        ]
        details = {"104": ["RapOnly", "RO", 500, -1],
                   "101": ["Fedora", "FED", 1100, 1200]}
        inst = {i["ccid"]: i for i in
                ccid_gate.fetch_instances(_FakeClient(raw, details), user_id=0)}
        r = inst["ccid-r"]
        self.assertEqual(r["value"], -1)
        self.assertEqual(r["effective_value"], 500)
        self.assertTrue(r["is_rap_only"])
        v = inst["ccid-v"]
        self.assertEqual(v["value"], 1200)
        self.assertEqual(v["effective_value"], 1200)
        self.assertFalse(v["is_rap_only"])

    def _seed_images_cache(self, data):
        path = state.store_path(ccid_gate._IMAGES_CACHE_FILE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(data, f)

    def _fresh(self, url):
        """A cache entry the TTL still considers valid."""
        return {"url": url, "at": int(time.time())}

    def test_image_cache_skips_cached_and_persists(self):
        client = _FakeClient(_RAW, _DETAILS, thumbs={"101": "https://x/f.png"})
        ccid_gate.fetch_instances(client, user_id=0)
        with open(state.store_path(ccid_gate._IMAGES_CACHE_FILE)) as f:
            stored = json.load(f)
        # stored in the {url, at} shape, not a bare string
        self.assertEqual("https://x/f.png", stored["101"]["url"])
        self.assertIsInstance(stored["101"]["at"], int)
        # second run: 101 served from cache, only the uncached ids fetched
        client2 = _FakeClient(_RAW, _DETAILS, thumbs={})
        inst2 = ccid_gate.fetch_instances(client2, user_id=0)
        self.assertEqual(client2.requested_ids, ["102", 103])
        self.assertEqual(inst2[0]["image_url"], "https://x/f.png")

    def test_image_cache_fetches_only_missing(self):
        self._seed_images_cache({"101": self._fresh("https://x/f.png")})
        client = _FakeClient(_RAW, _DETAILS, thumbs={"102": "https://x/c.png"})
        inst = ccid_gate.fetch_instances(client, user_id=0)
        self.assertEqual(client.requested_ids, ["102", 103])
        self.assertEqual(inst[0]["image_url"], "https://x/f.png")
        self.assertEqual(inst[1]["image_url"], "https://x/c.png")

    def test_expired_entry_is_refetched(self):
        """A Roblox thumbnail url 403s after 180 days; a cached entry past the
        TTL must not be trusted or the image is gone for good."""
        stale = int(time.time()) - (ccid_gate._IMAGES_TTL_SECONDS + 60)
        self._seed_images_cache({"101": {"url": "https://old/f.png", "at": stale}})
        client = _FakeClient(_RAW, _DETAILS, thumbs={"101": "https://new/f.png"})
        inst = ccid_gate.fetch_instances(client, user_id=0)
        self.assertIn("101", client.requested_ids)
        self.assertEqual(inst[0]["image_url"], "https://new/f.png")

    def test_legacy_string_entry_is_treated_as_expired(self):
        """Cache files written before the TTL existed must heal, not rot."""
        self._seed_images_cache({"101": "https://old/f.png"})
        client = _FakeClient(_RAW, _DETAILS, thumbs={"101": "https://new/f.png"})
        inst = ccid_gate.fetch_instances(client, user_id=0)
        self.assertIn("101", client.requested_ids)
        self.assertEqual(inst[0]["image_url"], "https://new/f.png")
        with open(state.store_path(ccid_gate._IMAGES_CACHE_FILE)) as f:
            self.assertEqual("https://new/f.png", json.load(f)["101"]["url"])

    def test_image_url_reads_both_forms(self):
        self.assertEqual("u", ccid_gate.image_url("u"))
        self.assertEqual("u", ccid_gate.image_url({"url": "u", "at": 1}))
        self.assertEqual("", ccid_gate.image_url(None))
        self.assertEqual("", ccid_gate.image_url({"url": ""}))

    def test_corrupt_image_cache_starts_empty(self):
        path = state.store_path(ccid_gate._IMAGES_CACHE_FILE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("{not json")
        client = _FakeClient(_RAW, _DETAILS, thumbs={"101": "https://x/f.png"})
        inst = ccid_gate.fetch_instances(client, user_id=0)
        self.assertEqual(inst[0]["image_url"], "https://x/f.png")


class TestSessionExclusions(StableTmpTestCase):
    def setUp(self):
        super().setUp()
        state.clear_session_exclusions()

    def tearDown(self):
        state.clear_session_exclusions()
        super().tearDown()

    def test_scoped_sets(self):
        state.toggle_session_ccid("upgrade", "ccid-a", True)
        state.toggle_session_ccid("hard", "ccid-c", True)
        self.assertEqual(ccid_gate.get_excluded_ccids("upgrade"), {"ccid-a"})
        self.assertEqual(ccid_gate.get_excluded_ccids("hard"), {"ccid-c"})

    def test_apply_splits_kept_and_excluded(self):
        instances = [{"ccid": x, "name": x} for x in ("a", "b", "c")]
        kept, excluded = ccid_gate.apply_exclusions(instances, {"b"})
        self.assertEqual([i["ccid"] for i in kept], ["a", "c"])
        self.assertEqual([i["ccid"] for i in excluded], ["b"])

    def test_apply_defaults_to_hard_session_set(self):
        state.toggle_session_ccid("hard", "a", True)
        instances = [{"ccid": x} for x in ("a", "b")]
        kept, excluded = ccid_gate.apply_exclusions(instances)
        self.assertEqual([i["ccid"] for i in excluded], ["a"])


if __name__ == "__main__":
    unittest.main()
