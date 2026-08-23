"""Tests for gate.ccid_gate (fake client, no network)."""

import shutil
import tempfile
import unittest
from unittest import mock

from core import state
from gate import ccid_gate


class _FakeClient:
    def __init__(self, raw_items, details):
        self._raw = raw_items
        self._details = details

    def iter_tradable_items(self, user_id):
        yield from self._raw

    def fetch_rolimons_item_details(self):
        return self._details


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
        patcher = mock.patch.object(state, "data_dir", lambda: self._tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)


class TestFetchInstances(StableTmpTestCase):
    def test_maps_fields_and_enriches(self):
        client = _FakeClient(_RAW, _DETAILS)
        inst = ccid_gate.fetch_instances(client, user_id=1)

        self.assertEqual(len(inst), 3)
        a = inst[0]
        self.assertEqual(a["ccid"], "ccid-a")
        self.assertEqual(a["asset_id"], "101")    # real payload targetIds are strings
        self.assertEqual(a["name"], "Fedora")
        self.assertEqual(a["serial_number"], 3)
        self.assertTrue(a["is_on_hold"])
        self.assertEqual(a["rap"], 1100)
        self.assertEqual(a["value"], 1200)

        b = inst[1]
        self.assertEqual(b["name"], "Chroma")     # itemName null -> rolimons fallback
        self.assertFalse(b["is_on_hold"])

        c = inst[2]
        self.assertEqual(c["name"], "ID:103")     # no name anywhere
        self.assertIsNone(c["rap"])               # not in details
        self.assertIsNone(c["value"])


class TestExclusions(StableTmpTestCase):
    def test_crud_roundtrip(self):
        ccid_gate.set_excluded("ccid-a", True)
        ccid_gate.set_excluded("ccid-c", True)
        self.assertEqual(ccid_gate.get_excluded_ccids(), {"ccid-a", "ccid-c"})

        ccid_gate.set_excluded("ccid-a", False)
        self.assertEqual(ccid_gate.get_excluded_ccids(), {"ccid-c"})

    def test_apply_splits_kept_and_excluded(self):
        instances = [{"ccid": x, "name": x} for x in ("a", "b", "c")]
        kept, excluded = ccid_gate.apply_exclusions(instances, {"b"})
        self.assertEqual([i["ccid"] for i in kept], ["a", "c"])
        self.assertEqual([i["ccid"] for i in excluded], ["b"])

    def test_apply_reads_store_by_default(self):
        state.add_exclusion("a")
        instances = [{"ccid": x} for x in ("a", "b")]
        kept, excluded = ccid_gate.apply_exclusions(instances)
        self.assertEqual([i["ccid"] for i in excluded], ["a"])


if __name__ == "__main__":
    unittest.main()
