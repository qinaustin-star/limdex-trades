"""Tests for finders.upgrade_finder (parity port of RolimonsUpgradeFinder)."""

import tempfile
import shutil
import unittest
from unittest import mock

from finders import upgrade_finder as uf


def _pool():
    """Small Rolimons V3-style pool keyed by asset id."""
    def it(i, name, acr, value, rap, demand, bundle=False, valued=True):
        return {"id": i, "name": name, "acronym": acr,
                "value": value if valued else rap, "rap": rap,
                "demand": demand, "is_valued": valued,
                "is_projected": False, "is_bundle": bundle}
    return {
        1: it(1, "Alpha", "A", 10000, 9000, 2),
        2: it(2, "Beta", "B", 10000, 8000, 1),
        3: it(3, "Gamma", "G", 20000, 15000, 3),
        6: it(6, "Zeta", "Z", 28400, 26000, 2),
        7: it(7, "Eta", "H", 47000, 40000, 2),
        8: it(8, "Theta", "T", 12000, 11000, 1),
        9: it(9, "Iota", "I", 100, 90, 1),
    }


def _cfg(**over):
    cfg = {
        "upgrade_targets": {"3_items": "5-7%"},
        "blacklisted_ids": [], "blacklisted_ccids": [],
        "whitelisted_ids": [], "whitelisted_ccids": [],
        "include_unassigned_demand": False,
        "exclude_bundles": True,
        "max_target_value": None,
        "max_item_percentage": 100,
        "superset_prevention": True,
        "robux": 0, "robux_group_amount": 10, "robux_tolerance_pct": 10,
        "drop_detection": {"enabled": False},
    }
    cfg.update(over)
    return cfg


class StableTmpTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="ua_upg_test_")
        p = mock.patch.object(uf.state, "data_dir", return_value=self._tmp)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)


class TestParsePercentageRange(unittest.TestCase):
    def test_window(self):
        self.assertEqual(uf.parse_percentage_range("5-7%"), (0.05, 0.07))

    def test_reversed_sorted(self):
        self.assertEqual(uf.parse_percentage_range("7-5"), (0.05, 0.07))

    def test_single(self):
        self.assertEqual(uf.parse_percentage_range("5%"), (0.05, 0.05))

    def test_garbage(self):
        self.assertEqual(uf.parse_percentage_range("abc"), (0.0, 0.0))


class TestBuildPool(unittest.TestCase):
    def test_unvalued_falls_back_to_rap_and_bundles_flagged(self):
        details = {"assets": {
            "9": ["Nine", "N", 500, -1, 0, 2, 0, 0],
            "10": ["Bund", "BU", 700, 700, 0, 1, 0, 0],
        }, "bundles": {"10": ["Bund", "BU", 700, 700, 0, 1, 0, 0]}}
        pool = uf.build_rolimons_pool(details)
        self.assertEqual(pool[9]["value"], 500)      # -1 -> rap fallback
        self.assertFalse(pool[9]["is_valued"])
        self.assertTrue(pool[10]["is_bundle"])


class TestFinderCore(unittest.TestCase):
    def _finder(self, inv, **over):
        f = uf._Finder(_cfg(**over), _pool(), list(inv), {}, {})
        f.rebuild_sorted_targets()
        return f

    def test_basic_match_and_naming(self):
        f = self._finder([1, 1, 2])
        f.find_upgrades()
        res = f.build_results()
        self.assertEqual(len(res), 1)
        r = res[0]
        self.assertEqual(r["get_id"], 6)             # Zeta 28400 in [28037, 28571]
        self.assertEqual(r["group_name"], "UpZ1")    # acronym + rank
        self.assertEqual(r["give_ids"], [1, 1, 2])
        self.assertAlmostEqual(r["overpay_pct"], 30000 / 28400 - 1)

    def test_no_target_in_window(self):
        f = self._finder([1, 2])  # 2-item combos unused (only 3_items configured)
        f.find_upgrades()
        self.assertEqual(f.best_upgrades, {})

    def test_superset_prevention_blocks_same_target_4item(self):
        # (1,1,2)=30000 -> Zeta(28400) registers subset {1,2} under target 6.
        # (1,1,2,9)=30100 -> Zeta window [28131,28667] also contains it;
        # superset prevention must block the SAME-target 4-item upgrade.
        f = self._finder([1, 1, 2, 9],
                         **{"upgrade_targets": {"3_items": "5-7%", "4_items": "5-7%"}})
        f.find_upgrades()
        self.assertEqual(list(f.best_upgrades.keys()), [6])
        self.assertEqual(f.best_upgrades[6]["give_ids"], [1, 1, 2])  # 3-item kept

    def test_superset_prevention_disabled_prefers_more_items(self):
        f = self._finder([1, 1, 2, 9], superset_prevention=False,
                         **{"upgrade_targets": {"3_items": "5-7%", "4_items": "5-7%"}})
        f.find_upgrades()
        self.assertIn(6, f.best_upgrades)
        self.assertEqual(f.best_upgrades[6]["give_ids"], [1, 1, 2, 9])  # replaced

    def test_max_item_percentage_filters_combo(self):
        # (1,1,2,3)=50000 -> Eta(47000) overpay 6.38%. Gamma=20000 is 40% of
        # total: passes at pct=50, filtered at pct=35.
        base = {"upgrade_targets": {"4_items": "5-7%"}, "superset_prevention": False}
        f_ok = self._finder([1, 1, 2, 3], max_item_percentage=50, **base)
        f_ok.find_upgrades()
        self.assertIn(7, f_ok.best_upgrades)

        f_strict = self._finder([1, 1, 2, 3], max_item_percentage=35, **base)
        f_strict.find_upgrades()
        self.assertNotIn(7, f_strict.best_upgrades)

    def test_blacklisted_target_blocked_whitelist_wins(self):
        f = self._finder([1, 1, 2], blacklisted_ids=[6])
        f.find_upgrades()
        self.assertEqual(f.best_upgrades, {})

        f2 = self._finder([1, 1, 2], blacklisted_ids=[6], whitelisted_ids=[6])
        f2.find_upgrades()
        self.assertIn(6, f2.best_upgrades)

    def test_demand_filter(self):
        pool = _pool()
        pool[6]["demand"] = -1
        f = uf._Finder(_cfg(), pool, [1, 1, 2], {}, {})
        f.rebuild_sorted_targets()
        f.find_upgrades()
        self.assertEqual(f.best_upgrades, {})  # unassigned demand skipped

        f2 = uf._Finder(_cfg(include_unassigned_demand=True), pool, [1, 1, 2], {}, {})
        f2.rebuild_sorted_targets()
        f2.find_upgrades()
        self.assertIn(6, f2.best_upgrades)

    def test_custom_target_with_robux_groups(self):
        # aim 28400 adjusted by avg overpay 6% -> 30104; give 30000 + robux 100.
        f = uf._Finder(_cfg(robux=100, robux_group_amount=10), _pool(), [1, 1, 2],
                       {}, {6: 28400.0})
        f.rebuild_sorted_targets()
        f.find_upgrades()
        self.assertIn(6, f.best_upgrades)
        e = f.best_upgrades[6]
        self.assertEqual(e["robux_added"], 100)
        self.assertEqual(e["give_value"], 30100)


class TestScanInventory(StableTmpTestCase):
    class FakeClient:
        def __init__(self, pages):
            self._pages = pages

        def iter_tradable_items(self, user_id):
            for page in self._pages:
                yield from page

    def test_counts_holds_and_exclusions(self):
        # iter_tradable_items yields flattened per-copy instances.
        pages = [[
            {"collectibleItemInstanceId": "cc1", "itemTarget": {"targetId": "1"},
             "itemName": "Alpha", "isOnHold": False},
            {"collectibleItemInstanceId": "cc2", "itemTarget": {"targetId": "1"},
             "itemName": "Alpha", "isOnHold": True},
            {"collectibleItemInstanceId": "cc3", "itemTarget": {"targetId": "3"},
             "itemName": "Gamma", "isOnHold": False},
        ]]
        pool = _pool()
        inv = uf.scan_inventory(self.FakeClient(pages), 1234567890, pool,
                                blacklisted_ccids={"cc3"}, whitelisted_ccids=set())
        # Alpha: 2 total, 1 held -> 1 usable; Gamma: its only copy excluded.
        self.assertEqual(inv, [1])

    def test_whitelisted_hold_ignored(self):
        pages = [[
            {"collectibleItemInstanceId": "cc2", "itemTarget": {"targetId": "1"},
             "itemName": "Alpha", "isOnHold": True},
        ]]
        inv = uf.scan_inventory(self.FakeClient(pages), 1234567890, _pool(),
                                blacklisted_ccids=set(), whitelisted_ccids={"cc2"})
        self.assertEqual(inv, [1])

    def test_include_on_hold_toggle(self):
        pages = [[
            {"collectibleItemInstanceId": "cc2", "itemTarget": {"targetId": "1"},
             "itemName": "Alpha", "isOnHold": True},
            {"collectibleItemInstanceId": "cc3", "itemTarget": {"targetId": "3"},
             "itemName": "Gamma", "isOnHold": True},
        ]]
        # toggle off (default): held+unwhitelisted excluded, whitelist override intact
        inv = uf.scan_inventory(self.FakeClient(pages), 1234567890, _pool(),
                                blacklisted_ccids=set(),
                                whitelisted_ccids={"cc2"})
        self.assertEqual(inv, [1])
        # toggle on: everything usable
        inv = uf.scan_inventory(self.FakeClient(pages), 1234567890, _pool(),
                                blacklisted_ccids=set(),
                                whitelisted_ccids=set(), include_on_hold=True)
        self.assertEqual(inv, [1, 3])


class TestGenerateEndToEnd(StableTmpTestCase):
    class FakeClient:
        def __init__(self, details, pages):
            self._details = details
            self._pages = pages

        def fetch_rolimons_item_details(self):
            return self._details

        def iter_tradable_items(self, user_id):
            for page in self._pages:
                yield from page

    def test_full_pipeline_gate_exclusions_applied(self):
        details = {"assets": {str(i): [it["name"], it["acronym"], it["rap"],
                                       it["value"] if it["is_valued"] else -1,
                                       0, it["demand"], 0, 0]
                              for i, it in _pool().items()}, "bundles": {}}
        pages = [[
            {"collectibleItemInstanceId": "keep1", "itemTarget": {"targetId": "1"},
             "isOnHold": False},
            {"collectibleItemInstanceId": "keep2", "itemTarget": {"targetId": "1"},
             "isOnHold": False},
            {"collectibleItemInstanceId": "gone", "itemTarget": {"targetId": "1"},
             "isOnHold": False},
            {"collectibleItemInstanceId": "b2", "itemTarget": {"targetId": "2"},
             "isOnHold": False},
        ]]
        client = self.FakeClient(details, pages)
        res = uf.generate_upgrades(client, _cfg(), 1234567890,
                                   excluded_ccids={"gone"})
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["get_name"], "Zeta")
        self.assertEqual(res[0]["group_name"], "UpZ1")
        self.assertEqual(res[0]["give_ids"], [1, 1, 2])

    def test_empty_details_returns_empty(self):
        client = self.FakeClient(None, [])
        self.assertEqual(uf.generate_upgrades(client, _cfg(), 1), [])


if __name__ == "__main__":
    unittest.main()
