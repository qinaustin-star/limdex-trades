"""Tests for finders.upgrade_finder (parity port of RolimonsUpgradeFinder)."""

import os
import tempfile
import shutil
import unittest
from decimal import Decimal
from unittest import mock

from finders import upgrade_finder as uf
from finders import drop_detection as dd_mod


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
        self.assertAlmostEqual(r["market_overpay_pct"], 30000 / 28400 - 1)
        self.assertEqual(r["give_rap"], 26000)
        self.assertEqual(r["get_rap"], 26000)
        self.assertFalse(r["get_is_rap_only"])
        self.assertIsNone(r["target_aim"])
        self.assertIsNone(r["adjusted_target_aim"])
        self.assertIsNone(r["target_window"])
        pricing = {p["id"]: p for p in r["give_pricing"]}
        self.assertEqual(pricing[1]["quantity"], 2)
        self.assertEqual(pricing[1]["effective_value"], 10000)
        self.assertEqual(pricing[1]["source"], "rolimons_value")
        self.assertFalse(pricing[1]["is_rap_only"])
        self.assertEqual(pricing[2]["quantity"], 1)
        self.assertEqual(pricing[2]["effective_value"], 10000)
        self.assertEqual(pricing[2]["source"], "rolimons_value")

    def test_direct_finder_defaults_give_sources_to_file(self):
        f = uf._Finder(_cfg(), _pool(), [1, 1, 2], {1: 10000}, {})
        f.rebuild_sorted_targets()
        f.find_upgrades()
        pricing = {p["id"]: p for p in f.build_results()[0]["give_pricing"]}
        self.assertEqual(pricing[1]["source"], "custom_values.txt")
        self.assertEqual(pricing[1]["effective_value"], 10000)
        self.assertEqual(pricing[2]["source"], "rolimons_value")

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
        self.assertEqual(e["give_ids"], [1, 1, 2])
        self.assertAlmostEqual(e["overpay_pct"], 30100 / 30104 - 1)
        self.assertAlmostEqual(e["market_overpay_pct"], 30100 / 28400 - 1)
        self.assertAlmostEqual(e["target_aim"], 28400.0)
        self.assertAlmostEqual(e["adjusted_target_aim"], 30104.0)
        lo, hi = e["target_window"]
        self.assertAlmostEqual(lo, 29802.96)
        self.assertAlmostEqual(hi, 30405.04)
        r = f.build_results()[0]
        self.assertAlmostEqual(r["target_aim"], 28400.0)
        self.assertAlmostEqual(r["adjusted_target_aim"], 30104.0)
        self.assertAlmostEqual(r["market_overpay_pct"], 30100 / 28400 - 1)
        self.assertAlmostEqual(r["overpay_pct"], 30100 / 30104 - 1)
        self.assertEqual(r["give_ids"], [1, 1, 2])
        self.assertEqual(r["get_name"], "Zeta")
        self.assertEqual(r["robux_added"], 100)

    def test_usd_upgrade_converts_robux_without_float_math(self):
        pool = {
            1: {"id": 1, "name": "A", "acronym": "A", "value": Decimal("0.10"),
                "rap": 1000, "demand": 1, "is_valued": True, "is_bundle": False},
            2: {"id": 2, "name": "B", "acronym": "B", "value": Decimal("0.10"),
                "rap": 1000, "demand": 1, "is_valued": True, "is_bundle": False},
            3: {"id": 3, "name": "C", "acronym": "C", "value": Decimal("0.10"),
                "rap": 1000, "demand": 1, "is_valued": True, "is_bundle": False},
            4: {"id": 4, "name": "D", "acronym": "D", "value": Decimal("0.60"),
                "rap": 1000, "demand": 1, "is_valued": True, "is_bundle": False},
        }
        cfg = _cfg(robux=100, robux_group_amount=100,
                   upgrade_targets={"3_items": "0%"})
        f = uf._Finder(cfg, pool, [1, 2, 3], {}, {}, basis="routility_usd",
                       pricing_snapshot={"conversion": {"enabled": True,
                                                        "usd_per_1000": "3"}})
        f.rebuild_sorted_targets()
        f.find_upgrades()
        self.assertEqual(f.best_upgrades[4]["robux_added"], 100)
        self.assertEqual(f.best_upgrades[4]["give_value"], Decimal("0.600"))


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
                                skipped_ccids={"cc3"})
        # Alpha: 2 total, 1 held -> 1 usable; Gamma: its only copy excluded.
        self.assertEqual(inv, [1])

    def test_hold_included_un_Xes_clock_card(self):
        pages = [[
            {"collectibleItemInstanceId": "cc2", "itemTarget": {"targetId": "1"},
             "itemName": "Alpha", "isOnHold": True},
        ]]
        inv = uf.scan_inventory(self.FakeClient(pages), 1234567890, _pool(),
                                skipped_ccids=set(), hold_included={"cc2"})
        self.assertEqual(inv, [1])

    def test_held_skipped_unless_hold_included(self):
        pages = [[
            {"collectibleItemInstanceId": "cc2", "itemTarget": {"targetId": "1"},
             "itemName": "Alpha", "isOnHold": True},
            {"collectibleItemInstanceId": "cc3", "itemTarget": {"targetId": "3"},
             "itemName": "Gamma", "isOnHold": True},
        ]]
        # held copies skipped by default (no un-X), one re-included via un-X
        inv = uf.scan_inventory(self.FakeClient(pages), 1234567890, _pool(),
                                skipped_ccids=set(), hold_included={"cc2"})
        self.assertEqual(inv, [1])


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

    def test_give_pricing_sources_and_effective_values(self):
        details = {"assets": {
            "100": ["ItA", "IA", 4500, 5000, -1, 2, 0, 0],
            "200": ["ItB", "IB", 3500, 4000, -1, 1, 0, 0],
            "300": ["ItC", "IC", 2800, 3000, -1, 1, 0, 0],
            "400": ["ItD", "ID", 2500, -1, -1, 1, 0, 0],
            "900": ["TgtA", "TA", 14000, 15000, -1, 2, 0, 0],
            "901": ["TgtB", "TB", 15600, -1, -1, 1, 0, 0],
        }, "bundles": {}}
        pages = [[
            {"collectibleItemInstanceId": "a1", "itemTarget": {"targetId": "100"},
             "isOnHold": False},
            {"collectibleItemInstanceId": "a2", "itemTarget": {"targetId": "100"},
             "isOnHold": False},
            {"collectibleItemInstanceId": "b1", "itemTarget": {"targetId": "200"},
             "isOnHold": False},
            {"collectibleItemInstanceId": "c1", "itemTarget": {"targetId": "300"},
             "isOnHold": False},
            {"collectibleItemInstanceId": "d1", "itemTarget": {"targetId": "400"},
             "isOnHold": False},
        ]]
        client = self.FakeClient(details, pages)
        with mock.patch.object(uf, "load_custom_values",
                               return_value={100: 8000, 200: 6000}), \
             mock.patch.object(uf, "load_target_values", return_value={}):
            res = uf.generate_upgrades(client, _cfg(), 1,
                                       value_overrides={"100": 7000})
        by_get = {r["get_id"]: r for r in res}
        self.assertEqual(set(by_get), {900, 901})

        a = by_get[900]
        self.assertEqual(a["give_ids"], [100, 200, 300])
        self.assertEqual(a["give_value"], 16000)
        pa = {p["id"]: p for p in a["give_pricing"]}
        self.assertEqual((pa[100]["quantity"], pa[100]["effective_value"],
                          pa[100]["source"]), (1, 7000, "ui_override"))
        self.assertEqual((pa[200]["quantity"], pa[200]["effective_value"],
                          pa[200]["source"]), (1, 6000, "custom_values.txt"))
        self.assertEqual((pa[300]["quantity"], pa[300]["effective_value"],
                          pa[300]["source"]), (1, 3000, "rolimons_value"))
        self.assertFalse(pa[100]["is_rap_only"])
        self.assertFalse(pa[200]["is_rap_only"])
        self.assertEqual(a["give_rap"], 10800)
        self.assertEqual(a["get_rap"], 14000)
        self.assertFalse(a["get_is_rap_only"])
        self.assertAlmostEqual(a["market_overpay_pct"], 16000 / 15000 - 1)
        self.assertIsNone(a["target_aim"])

        b = by_get[901]
        self.assertEqual(b["give_ids"], [100, 100, 400])
        self.assertEqual(b["give_value"], 16500)
        pb = {p["id"]: p for p in b["give_pricing"]}
        self.assertEqual((pb[100]["quantity"], pb[100]["effective_value"],
                          pb[100]["source"]), (2, 7000, "ui_override"))
        self.assertEqual((pb[400]["quantity"], pb[400]["effective_value"],
                          pb[400]["source"]), (1, 2500, "rolimons_rap"))
        self.assertTrue(pb[400]["is_rap_only"])
        self.assertEqual(b["give_rap"], 11500)
        self.assertEqual(b["get_rap"], 15600)
        self.assertTrue(b["get_is_rap_only"])
        self.assertAlmostEqual(b["market_overpay_pct"], 16500 / 15600 - 1)

    def test_empty_details_returns_empty(self):
        client = self.FakeClient(None, [])
        self.assertEqual(uf.generate_upgrades(client, _cfg(), 1), [])


class TestGenerationMetadata(StableTmpTestCase):
    """BF-13: per-generation metadata (details snapshot ts + drop status)."""

    class FakeClient:
        def __init__(self, details, pages, ts=None):
            self._details = details
            self._pages = pages
            if ts is not None:
                self._details_cache = (ts, details)

        def fetch_rolimons_item_details(self):
            return self._details

        def iter_tradable_items(self, user_id):
            for page in self._pages:
                yield from page

    def setUp(self):
        super().setUp()
        uf.state.clear_session_exclusions()
        self.addCleanup(uf.state.clear_session_exclusions)
        self._orig_skip = dd_mod.last_skip_reason
        dd_mod.last_skip_reason = None
        self._orig_cache = (dd_mod._best_prices_cache, dd_mod._best_prices_ts)
        dd_mod._best_prices_cache = None
        dd_mod._best_prices_ts = 0.0
        p = mock.patch.object(dd_mod, "data_dir", return_value=self._tmp)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        dd_mod.last_skip_reason = self._orig_skip
        dd_mod._best_prices_cache, dd_mod._best_prices_ts = self._orig_cache

    def _details_payload(self):
        return {"assets": {str(i): [it["name"], it["acronym"], it["rap"],
                                    it["value"] if it["is_valued"] else -1,
                                    0, it["demand"], 0, 0]
                           for i, it in _pool().items()}, "bundles": {}}

    def _pages(self):
        return [[
            {"collectibleItemInstanceId": "k1", "itemTarget": {"targetId": "1"},
             "isOnHold": False},
            {"collectibleItemInstanceId": "k2", "itemTarget": {"targetId": "1"},
             "isOnHold": False},
            {"collectibleItemInstanceId": "k3", "itemTarget": {"targetId": "1"},
             "isOnHold": False},
            {"collectibleItemInstanceId": "b2", "itemTarget": {"targetId": "2"},
             "isOnHold": False},
        ]]

    def _enabled_dd_cfg(self, **over):
        d = {"enabled": True, "price_ranges": {"0-200000": 100},
             "max_value_threshold": 100000, "drop_whitelist": [],
             "log_file": "dropped_items.txt"}
        d.update(over)
        return _cfg(drop_detection=d)

    def test_disabled_status_after_prior_failure_and_attached(self):
        dd_mod.last_skip_reason = "best-price fetch failed"
        client = self.FakeClient(self._details_payload(), self._pages(), ts=111.0)
        generation = {}
        res = uf.generate_upgrades(client, _cfg(), 7, generation=generation)
        self.assertIsInstance(res, list)
        self.assertTrue(res)
        self.assertEqual(generation["drop_detection"]["state"], "disabled")
        self.assertIsNone(generation["drop_detection"]["reason"])
        self.assertEqual(generation["itemdetails_fetched_at"], 111.0)
        self.assertTrue(all(r["generation"] is generation for r in res))

    def test_empty_results_still_fill_generation(self):
        client = self.FakeClient(self._details_payload(), [], ts=222.0)
        generation = {}
        res = uf.generate_upgrades(client, _cfg(), 7, generation=generation)
        self.assertEqual(res, [])
        self.assertEqual(generation["itemdetails_fetched_at"], 222.0)
        self.assertEqual(generation["drop_detection"]["state"], "disabled")

    def test_details_timestamp_absent_cache_is_none(self):
        client = self.FakeClient(self._details_payload(), [])
        generation = {}
        uf.generate_upgrades(client, _cfg(), 7, generation=generation)
        self.assertIsNone(generation["itemdetails_fetched_at"])

    def test_details_unavailable_enabled_reports_failed(self):
        client = self.FakeClient(None, [])
        generation = {}
        res = uf.generate_upgrades(client, self._enabled_dd_cfg(), 7,
                                   generation=generation)
        self.assertEqual(res, [])
        self.assertEqual(generation["drop_detection"]["state"], "failed")
        self.assertIn("itemdetails unavailable",
                      generation["drop_detection"]["reason"])

    def test_details_unavailable_disabled_reports_disabled(self):
        client = self.FakeClient(None, [])
        generation = {}
        res = uf.generate_upgrades(client, _cfg(), 7, generation=generation)
        self.assertEqual(res, [])
        self.assertEqual(generation["drop_detection"]["state"], "disabled")

    def test_upgrade_skips_exceptions_and_uses_fixed_levels_for_both_sources(self):
        details = self._details_payload()
        for item_id, value, rap in (("1", 26000, 24500), ("2", 42000, 39000), ("3", 25000, 24500)):
            details["assets"][item_id][2:4] = [rap, value]
        values = {i: row[3] for i, row in details["assets"].items()}
        prices = {int(i): row[2] for i, row in details["assets"].items()}
        for basis in ("rolimons_value", "routility_value"):
            for exceptions in ([], ["2"]):
                with self.subTest(basis=basis, exceptions=exceptions):
                    client = self.FakeClient(details, [])
                    with mock.patch.object(dd_mod, "fetch_best_prices", return_value=prices):
                        cfg = self._enabled_dd_cfg(drop_whitelist=exceptions)
                        cfg.update(blacklisted_ids=[2], whitelisted_ids=[2])
                        uf.generate_upgrades(client, cfg,
                                             7, basis=basis, pricing_snapshot={"basis": basis, "prices": values},
                                             routility_items={i: {"value": v} for i, v in values.items()})
                    self.assertEqual("Beta" in client.last_gen_drops, not exceptions)
                    self.assertNotIn("Alpha", client.last_gen_drops)

    def test_enabled_full_run_reports_applied_and_counts(self):
        details = self._details_payload()
        details["assets"]["6"][2] = 28000  # RAP at the preceding tier so the valid upgrade survives.
        client = self.FakeClient(details, self._pages(), ts=333.0)
        priced = {i: 999999 for i in _pool()}
        generation = {}
        with mock.patch.object(dd_mod, "fetch_best_prices", return_value=priced):
            res = uf.generate_upgrades(client, self._enabled_dd_cfg(), 7,
                                       generation=generation)
        st = generation["drop_detection"]
        self.assertEqual(st["state"], "applied")
        self.assertGreater(st["eligible_count"], 0)
        self.assertEqual(st["checked_count"], st["eligible_count"])
        self.assertEqual(st["missing_best_price_count"], 0)
        self.assertTrue(res)

    def test_apply_target_invokes_shared_apply_when_disabled(self):
        called = {}
        real = uf.apply_drop_detection

        def spy(**kw):
            called["status"] = kw.get("status")
            return real(**kw)

        f = uf._Finder(_cfg(), _pool(), [], {}, {})
        f.rebuild_sorted_targets()
        status = {}
        with mock.patch.object(uf, "apply_drop_detection", side_effect=spy):
            f.apply_drop_detection_to_targets({"enabled": False}, status=status)
        self.assertIs(called.get("status"), status)
        self.assertEqual(status.get("state"), "disabled")
        self.assertEqual(f.last_dd_dropped_names, [])

    def test_generations_are_independent(self):
        client = self.FakeClient(self._details_payload(), [])
        g1, g2 = {}, {}
        with mock.patch.object(dd_mod, "fetch_best_prices", return_value=None):
            uf.generate_upgrades(client, self._enabled_dd_cfg(), 7, generation=g1)
        uf.generate_upgrades(client, _cfg(), 7, generation=g2)
        self.assertEqual(g1["drop_detection"]["state"], "failed")
        self.assertEqual(g2["drop_detection"]["state"], "disabled")
        self.assertIsNot(g1["drop_detection"], g2["drop_detection"])

    def test_rebuilt_client_new_details_ts_same_bestprice_ts(self):
        details = self._details_payload()
        c1 = self.FakeClient(details, [], ts=111.0)
        c2 = self.FakeClient(details, [], ts=222.0)
        inner = mock.Mock(return_value={i: 999999 for i in _pool()})
        g1, g2 = {}, {}
        with mock.patch.object(dd_mod, "fetch_catalog_best_prices",
                               side_effect=inner):
            uf.generate_upgrades(c1, self._enabled_dd_cfg(), 7, generation=g1)
            uf.generate_upgrades(c2, self._enabled_dd_cfg(), 7, generation=g2)
        self.assertEqual(inner.call_count, 1)
        self.assertEqual(g1["itemdetails_fetched_at"], 111.0)
        self.assertEqual(g2["itemdetails_fetched_at"], 222.0)
        bp1 = g1["drop_detection"]["best_prices_fetched_at"]
        self.assertIsNotNone(bp1)
        self.assertEqual(bp1, g2["drop_detection"]["best_prices_fetched_at"])


if __name__ == "__main__":
    unittest.main()
