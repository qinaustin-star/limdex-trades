"""Offline regressions for partial settings saves and source-pure generation."""
import json
import os
import tempfile
import unittest
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from core import config, pricing
from finders import upgrade_finder
from webui import server


def details_row(name, value=100, demand=2):
    return [name, name, 90, value, -1, demand, -1, 0]


class BackendCorrections(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "config.json")
        self.cfg = deepcopy(config._DEFAULTS)
        self.cfg["credentials"]["roblox_cookie"] = "fake-old-cookie"
        self.cfg["finders"]["upgrade"].update(
            max_target_value=None, max_item_percentage=100,
            include_unassigned_demand=True, upgrade_targets={"3_items": "0%"})
        self.cfg["finders"]["combo"]["include_unassigned_demand"] = True
        # These tests exercise the bundle-exclusion path explicitly; the
        # application's new/missing-setting default now includes bundles.
        self.cfg["finders"]["combo"]["exclude_bundles"] = True
        self.cfg["finders"]["upgrade"]["exclude_bundles"] = True
        self.cfg["drop_detection"]["enabled"] = False
        self.rows = {str(i): details_row(f"Item{i}") for i in (1, 2, 3, 4)}
        self.inventory = [1, 1, 1]
        self.fake = SimpleNamespace(
            bundle_ids={"4"}, _details_cache=(123, self.rows),
            fetch_rolimons_item_details=lambda: self.rows,
            iter_tradable_items=lambda uid: iter([
                {"itemTarget": {"targetId": str(i)},
                 "collectibleItemInstanceId": f"copy{n}"}
                for n, i in enumerate(self.inventory)]))
        self.ctx = {"cfg": self.cfg, "client": self.fake}
        self.catalog = {"items": {
            str(i): {"name": f"Item{i}", "value": Decimal("100"),
                     "usd": Decimal("1.00"), "priceBasis": "usd"}
            for i in (1, 2, 3, 4, 5)}, "fetched_at": 123, "revision": 7}
        for target, name, value in (
                (config, "data_dir", lambda: tmp.name),
                (server.state, "data_dir", lambda: tmp.name),
                (server, "_build_context", lambda force=False: self.ctx),
                (server, "_routility_service", lambda: SimpleNamespace(
                    catalog=lambda **kwargs: deepcopy(self.catalog))),
                (server, "_gate_snapshot", lambda: [])):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        for name in ("session_hard_ccids", "session_upgrade_ccids",
                     "session_upgrade_hold_included"):
            p = patch.object(server.state, name, set())
            p.start()
            self.addCleanup(p.stop)
        self.app = server.create_app(warm_context=False).test_client()

    def write_config(self, cfg):
        with open(self.path, "w", encoding="utf-8") as stream:
            json.dump(cfg, stream)

    def read_config(self):
        with open(self.path, encoding="utf-8") as stream:
            return json.load(stream)

    def test_published_rap_usd_is_available_but_generation_is_opt_in(self):
        row = {"priceBasis": "rap", "value": 8000, "usd": "27.00"}
        self.assertTrue(pricing.usd_available(row))
        self.assertFalse(pricing.usd_eligible(row))
        self.assertTrue(pricing.usd_eligible(row, {"include_valued": True}))
        self.assertFalse(pricing.usd_eligible(row, {"include_unvalued": True}))

    def test_unvalued_and_usd_classified_prices_follow_independent_policy(self):
        unvalued = {"priceBasis": "rap", "value": None, "usd": "1.25"}
        usd = {"priceBasis": "usd", "value": None, "usd": "2.00"}
        self.assertFalse(pricing.usd_eligible(unvalued, {"include_valued": True}))
        self.assertTrue(pricing.usd_eligible(unvalued, {"include_unvalued": True}))
        self.assertTrue(pricing.usd_eligible(usd))
        self.assertFalse(pricing.usd_available({"priceBasis": "usd", "usd": 0}))
        self.assertFalse(pricing.usd_available({"priceBasis": "usd", "usd": True}))
        self.assertFalse(pricing.usd_eligible({"priceBasis": "unknown", "value": 10, "usd": "3"},
                                              {"include_valued": True, "include_unvalued": True}))

    def test_usd_options_are_validated_saved_and_default_strict(self):
        clean = server._setup_data({"version": 6, "pricing_inputs": {
            "routility_usd": {"usd_options": {"include_valued": True}}}})
        self.assertEqual(clean["pricing_inputs"]["routility_usd"]["usd_options"],
                         {"include_valued": True})
        self.assertEqual(pricing.normalize_basis_inputs({}, "routility_usd")["usd_options"],
                         {"include_valued": False, "include_unvalued": False})
        self.assertEqual(config._upgrade_loaded({})["pricing"]["basis_inputs"]["routility_usd"]["usd_options"],
                         {"include_valued": False, "include_unvalued": False})
        saved = config._upgrade_loaded({"pricing": {"basis_inputs": {"routility_usd": {
            "usd_options": {"include_valued": True, "include_unvalued": True}}}}})
        self.assertEqual(pricing.normalize_basis_inputs(saved, "routility_usd")["usd_options"],
                         {"include_valued": True, "include_unvalued": True})
        for value in (None, [], {"include_valued": "true"}, {"unknown": True}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                server._setup_data({"version": 6, "pricing_inputs": {
                    "routility_usd": {"usd_options": value}}})
        with self.assertRaises(ValueError):
            server._setup_data({"version": 6, "pricing_inputs": {
                "routility_value": {"usd_options": {"include_unvalued": True}}}})

    def test_usd_snapshot_prices_include_only_selected_valid_classifications(self):
        catalog = {"items": {
            "1": {"priceBasis": "usd", "usd": Decimal("2.50")},
            "2": {"priceBasis": "rap", "value": Decimal("8000"), "usd": Decimal("27.00")},
            "3": {"priceBasis": "rap", "value": None, "usd": Decimal("1.25")},
            "4": {"priceBasis": "unknown", "value": 1, "usd": Decimal("3.00")},
        }}
        default = pricing.make_snapshot("routility_usd", {}, catalog, {}, now=1)
        self.assertEqual(default["prices"], {"1": Decimal("2.50")})
        enabled = pricing.make_snapshot("routility_usd", {}, catalog, {}, now=1,
                                        usd_options={"include_valued": True,
                                                     "include_unvalued": True})
        self.assertEqual(enabled["prices"], {"1": Decimal("2.50"), "2": Decimal("27.00"),
                                              "3": Decimal("1.25")})

    def test_routility_snapshot_falls_back_to_own_rap_without_changing_usd_policy(self):
        catalog = {"items": {
            "1": {"value": Decimal("100"), "rap": Decimal("75")},
            "2": {"value": None, "rap": Decimal("75"), "priceBasis": "rap", "usd": "2.50"},
            "3": {"value": 0, "rap": Decimal("80")},
            "4": {"value": -1, "rap": Decimal("85")},
            "5": {"value": None, "rap": None},
        }}
        snapshot = pricing.make_snapshot("routility_value", {"5": 999}, catalog, {}, now=1)
        self.assertEqual(snapshot["prices"], {
            "1": Decimal("100"), "2": Decimal("75"), "3": Decimal("80"), "4": Decimal("85")})
        self.assertEqual(pricing.side_estimate({"2": 2}, 0, snapshot)["amount"], "150")
        self.assertFalse(pricing.usd_eligible(catalog["items"]["2"]))
        self.assertTrue(pricing.usd_eligible(catalog["items"]["2"], {"include_unvalued": True}))

    def test_routility_rap_fallback_reaches_real_combo_and_upgrade_generators(self):
        self.catalog["items"]["2"].update(value=None, rap=Decimal("100"))
        response = self.combo("routility_value")
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertIn([2, 2], [row["item_ids"] for row in response.get_json()["results"]])
        self.catalog["items"]["2"]["rap"] = Decimal("300")
        response = self.upgrade("routility_value")
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual([row["get_id"] for row in response.get_json()["results"]], [2])
        self.assertTrue(response.get_json()["results"][0]["get_is_rap_only"])

    def test_explicit_routility_bundle_identity_survives_missing_rolimons_metadata(self):
        self.catalog["items"] = {"10": {"id": "10", "bundleId": "10", "source_id": "123",
                                         "name": "Bundle", "value": Decimal("100"), "rap": Decimal("80")}}
        self.catalog["stale"] = False
        self.fake.bundle_ids = set()
        snapshot = pricing.make_snapshot("routility_value", {}, self.catalog, {}, now=1)
        self.assertEqual(upgrade_finder.build_source_pool({}, snapshot, self.catalog["items"]), {})
        pool = upgrade_finder.build_source_pool({}, snapshot, self.catalog["items"], exclude_bundles=False)
        self.assertTrue(pool[10]["is_bundle"])
        response = self.app.get("/api/pricing/catalog")
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertTrue(response.get_json()["items"]["10"]["is_bundle"])

    def test_combo_and_upgrade_routes_pass_independent_usd_options_into_snapshots(self):
        self.catalog["items"]["2"].update(priceBasis="rap", value=Decimal("100"))
        self.catalog["items"]["3"].update(priceBasis="rap", value=None)
        captured=[]
        def combos(items, targets, **kwargs):
            captured.append({int(item["id"]) for item in items})
            return []
        with patch.object(server.combo_finder, "generate_combos", combos):
            for options,want in (
                    ({}, {5}),
                    ({"include_valued": True}, {2, 5}),
                    ({"include_unvalued": True}, {3, 5})):
                response=self.combo(usd_options=options)
                self.assertEqual(response.status_code,200,response.get_json())
                self.assertEqual(captured[-1],want)
                self.assertEqual(response.get_json()["generation"]["pricing"]["usd_options"],
                                 {"include_valued":options.get("include_valued",False),
                                  "include_unvalued":options.get("include_unvalued",False)})
        with patch.object(server.upgrade_finder,"generate_upgrades",return_value=[]) as generate:
            response=self.upgrade(settings={"usd_options":{"include_unvalued":True}})
        self.assertEqual(response.status_code,200)
        snapshot=generate.call_args.kwargs["pricing_snapshot"]
        self.assertNotIn("2",snapshot["prices"])
        self.assertIn("3",snapshot["prices"])
        self.assertEqual(response.get_json()["generation"]["pricing"]["usd_options"],
                         {"include_valued":False,"include_unvalued":True})

    def test_partial_save_preserves_latest_disk_credentials_and_nested_siblings(self):
        latest = deepcopy(self.cfg)
        latest["credentials"]["roblox_cookie"] = "fake-synced-cookie"
        latest["finders"]["upgrade"]["robux"] = 70
        latest["finders"]["combo"]["blacklisted_ids"] = [88]
        latest["pricing"]["basis_inputs"] = {"routility_usd": {
            "usd_options": {"include_valued": True, "include_unvalued": True}}}
        self.write_config(latest)
        response = self.app.post("/api/config", json={
            "finders": {"combo": {"exclude_bundles": False}},
            "pricing": {"display_value_basis": "routility_usd",
                        "basis_inputs": {"routility_usd": {"usd_options": {"include_unvalued": False}}},
                        "robux_conversion": {"usd_per_1000": "2.50"}},
            "routility_drop_detection": {"enabled": True}})
        self.assertEqual(response.status_code, 200)
        saved = self.read_config()
        self.assertEqual(saved["credentials"]["roblox_cookie"], "fake-synced-cookie")
        self.assertEqual(saved["finders"]["upgrade"]["robux"], 70)
        self.assertEqual(saved["finders"]["combo"]["blacklisted_ids"], [88])
        self.assertFalse(saved["finders"]["combo"]["exclude_bundles"])
        self.assertEqual(saved["pricing"]["display_value_basis"], "routility_usd")
        self.assertEqual(saved["pricing"]["robux_conversion"],
                         {"enabled": True, "usd_per_1000": "2.50"})
        self.assertEqual(saved["pricing"]["basis_inputs"]["routility_usd"]["usd_options"],
                         {"include_valued": True, "include_unvalued": False})
        self.assertTrue(saved["routility_drop_detection"]["enabled"])
        self.assertFalse(saved["drop_detection"]["enabled"])

    def test_invalid_settings_are_rejected_without_mutation_or_save(self):
        bad_patches = [
            {"pricing": {"display_value_basis": "other"}},
            {"finders": {"upgrade": {"blacklisted_ids": [True]}}},
            {"finders": {"combo": {"whitelisted_ids": [2**53]}}},
            {"finders": {"combo": []}},
            *({"pricing": {"robux_conversion": {"usd_per_1000": rate}}}
              for rate in ("NaN", "Infinity", "0", "-1", True)),
            {"pricing": {"robux_conversion": {"enabled": "false"}}},
            {"pricing": []},
            *({section: value} for section in ("drop_detection", "routility_drop_detection")
              for value in ({"enabled": "false"}, {"max_value_threshold": -1},
                            {"max_value_threshold": "Infinity"},
                            {"price_ranges": {"10-1": 0}},
                            {"price_ranges": {"0-100": -1}},
                            {"price_ranges": {"0-100": "NaN"}},
                            {"price_ranges": {"0-100": "12.50"}},
                            {"drop_whitelist": [-1]}, {"drop_whitelist": [True]},
                            {"drop_whitelist": ["0"]}, {"drop_whitelist": "1,2"},
                            {"drop_whitelist": [2**53]}, [])),
        ]
        self.write_config(self.cfg)
        before = deepcopy(self.cfg)
        for changes in bad_patches:
            with self.subTest(changes=changes):
                self.cfg.clear()
                self.cfg.update(deepcopy(before))
                self.write_config(before)
                response = self.app.post("/api/config", json={
                    "app": {"theme": "light"}, **changes})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(self.cfg, before)
                self.assertEqual(self.read_config(), before)

    def test_finder_lists_round_trip_and_normalize_legacy_ids(self):
        for mode in ("combo", "upgrade"):
            edits = {"blacklisted_ids": ["101", 101, 202], "whitelisted_ids": ["158380697314856"]}
            patch = {"finders": {mode: edits}}
            self.assertEqual(self.app.post("/api/config", json=patch).status_code, 200)
            for cfg in (self.read_config(), config._upgrade_loaded(patch)):
                saved = cfg["finders"][mode]
                self.assertEqual(saved["blacklisted_ids"], [101, 202])
                self.assertEqual(saved["whitelisted_ids"], [158380697314856])

    def test_valid_detector_edits_are_numeric_and_preserve_other_ranges(self):
        response = self.app.post("/api/config", json={
            "routility_drop_detection": {"max_value_threshold": "200",
                "drop_whitelist": ["5"], "price_ranges": {"0-5000": "12"}}})
        self.assertEqual(response.status_code, 200)
        detector = self.read_config()["routility_drop_detection"]
        self.assertEqual(detector["max_value_threshold"], 200)
        self.assertEqual(detector["price_ranges"]["0-5000"], 12)
        self.assertEqual(detector["price_ranges"]["5001-20000"], 100)
        self.assertEqual(detector["drop_whitelist"], [5])

    def test_detector_exclusions_deduplicate_reload_and_clear_per_provider(self):
        for section in ("drop_detection", "routility_drop_detection"):
            ids = ["158380697314856", 5, "5", 158380697314856]
            expected = [158380697314856, 5]
            self.assertEqual(self.app.post("/api/config", json={
                section: {"drop_whitelist": ids}}).status_code, 200)
            self.assertEqual(self.read_config()[section]["drop_whitelist"], expected)
            legacy = config._upgrade_loaded({section: {"drop_whitelist": ids}})
            self.assertEqual(legacy[section]["drop_whitelist"], expected)
        self.assertEqual(self.app.post("/api/config", json={
            "drop_detection": {"drop_whitelist": []}}).status_code, 200)
        self.assertEqual(self.read_config()["drop_detection"]["drop_whitelist"], [])
        self.assertEqual(self.read_config()["routility_drop_detection"]["drop_whitelist"], expected)

    def test_deleting_detector_range_removes_only_named_range(self):
        response = self.app.post("/api/config", json={
            "routility_drop_detection": {"price_ranges": {"5001-20000": None}}})
        self.assertEqual(response.status_code, 200)
        ranges = self.read_config()["routility_drop_detection"]["price_ranges"]
        self.assertNotIn("5001-20000", ranges)
        self.assertIn("0-5000", ranges)

    def test_deleted_detector_ranges_stay_deleted_after_unrelated_save_and_reload(self):
        for section in ("drop_detection", "routility_drop_detection"):
            with self.subTest(section=section):
                self.assertEqual(self.app.post("/api/config", json={
                    section: {"price_ranges": {"5001-20000": None}}}).status_code, 200)
                self.assertEqual(self.app.post("/api/config", json={
                    "app": {"theme": "light"}}).status_code, 200)
                self.assertNotIn("5001-20000", self.read_config()[section]["price_ranges"])
                with patch.object(config, "migrate_source_data"):
                    reloaded = config.ensure_ready()
                self.assertNotIn("5001-20000", reloaded[section]["price_ranges"])
                self.assertIn("0-5000", reloaded[section]["price_ranges"])

    def combo(self, basis="routility_usd", **settings):
        return self.app.post("/api/combo/generate", json={
            "basis": basis, "anchor_asset_id": 1,
            "targets": {"2": "2.00" if basis == "routility_usd" else "200"},
            "generation_settings": settings})

    def test_combo_keeps_anchor_drops_and_bundles_out_of_source_pool(self):
        self.cfg["routility_drop_detection"]["enabled"] = True
        def detector(items, dd_config, **kwargs):
            return {i: row for i, row in items.items() if i != 3}
        with patch.object(server.drop_detection, "apply_drop_detection", detector):
            response = self.combo("routility_value")
        self.assertEqual(response.status_code, 200)
        rows = response.get_json()["results"]
        self.assertEqual([row["item_ids"] for row in rows], [[2, 2], [2, 5], [5, 5]])
        self.assertEqual(rows[1]["item_names"], ["Item2", "Item5"])

    def test_usd_combo_does_not_enable_rolimons_drop_detector(self):
        self.cfg["drop_detection"]["enabled"] = True
        def detector(items, dd_config, **kwargs):
            return {} if dd_config.get("enabled") else items
        with patch.object(server.drop_detection, "apply_drop_detection", detector):
            response = self.combo()
        self.assertEqual(response.status_code, 200)
        ids = {i for row in response.get_json()["results"] for i in row["item_ids"]}
        self.assertEqual(ids, {2, 3, 5})

    def test_combo_decimal_maximum_is_applied_numerically(self):
        response = self.combo(combo_max_item_value="0.90")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["results"], [])

    def upgrade(self, basis="routility_usd", settings=None, **extra):
        return self.app.post("/api/upgrade/generate", json={
            "basis": basis, "user_id": 1000,
            "generation_settings": settings or {}, **extra})

    def test_upgrade_never_uses_unpriced_rolimons_targets(self):
        self.rows["6"] = details_row("unpriced", value=3)
        self.catalog["items"]["2"]["usd"] = Decimal("3.00")
        response = self.upgrade()
        self.assertEqual(response.status_code, 200)
        rows = response.get_json()["results"]
        self.assertEqual([row["get_id"] for row in rows], [2])
        self.assertEqual(rows[0]["give_ids"], [1, 1, 1])

    def test_upgrade_never_uses_unpriced_rolimons_gives(self):
        self.rows["6"] = details_row("unpriced", value=1)
        self.inventory = [6, 6, 6]
        self.catalog["items"]["2"]["usd"] = Decimal("3.00")
        response = self.upgrade()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["results"], [])

    def test_upgrade_point_source_uses_integer_arithmetic(self):
        self.catalog["items"]["2"]["value"] = Decimal("300")
        response = self.upgrade("routility_value")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["get_id"] for row in response.get_json()["results"]], [2])

    def test_saved_point_target_aim_and_text_percentage_do_not_mix_numeric_types(self):
        self.catalog["items"]["2"]["value"] = Decimal("300")
        response = self.upgrade("routility_value", settings={
            "target_aims": {"2": "300"}, "upgrade": {"max_item_percentage": "100"}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["get_id"] for row in response.get_json()["results"]], [2])

    def test_usd_upgrade_source_only_candidates_keep_fallback_metadata_and_bundle_filter(self):
        self.rows = {"assets": self.rows, "bundles": {"4": details_row("bundle")}}
        self.fake.bundle_ids = set()
        self.inventory = [5, 5, 5]
        self.catalog["items"]["2"]["usd"] = Decimal("3.00")
        self.catalog["items"]["4"]["usd"] = Decimal("3.00")
        response = self.upgrade()
        self.assertEqual(response.status_code, 200)
        rows = response.get_json()["results"]
        self.assertEqual([row["get_id"] for row in rows], [2])
        self.assertEqual(rows[0]["give_names"], ["Item5"] * 3)

    def test_upgrade_source_filters_keep_whitelist_precedence_and_demand(self):
        self.catalog["items"]["2"]["usd"] = Decimal("3.00")
        up = self.cfg["finders"]["upgrade"]
        up["blacklisted_ids"] = [2]
        self.assertEqual(self.upgrade().get_json()["results"], [])
        up["whitelisted_ids"] = [2]
        self.assertEqual(len(self.upgrade().get_json()["results"]), 1)
        self.rows["2"][5] = -1
        up["include_unassigned_demand"] = False
        self.assertEqual(self.upgrade().get_json()["results"], [])

    def test_malformed_request_overrides_rejected_without_generation(self):
        for overrides in ([], {"1": True}, {"1": "Infinity"}, {"99": "1.25"}):
            with self.subTest(overrides=overrides):
                self.assertEqual(self.upgrade(value_overrides=overrides).status_code, 400)

    def test_upgrade_nested_and_legacy_maximum_are_retained_and_numeric(self):
        self.catalog["items"]["2"]["usd"] = Decimal("3.00")
        for settings in ({"upgrade": {"max_target_value": "2.50"}},
                         {"max_target_value": "2.50"}):
            with self.subTest(settings=settings):
                response = self.upgrade(settings=settings)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.get_json()["results"], [])

    def test_upgrade_request_overrides_use_one_validated_snapshot(self):
        self.catalog["items"]["2"]["usd"] = Decimal("6.00")
        response = self.upgrade(settings={"overrides": {"1": "1.00"}},
                                value_overrides={"1": "2.00"})
        self.assertEqual(response.status_code, 200)
        rows = response.get_json()["results"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(Decimal(rows[0]["give_value"]), Decimal("6.00"))
        meta = rows[0]["generation"]["pricing"]
        self.assertEqual(meta["input_overrides"], {"1": "2.00"})
        self.assertEqual(meta["effective_prices"]["1"], "2.00")

    def test_point_inputs_reject_fractions_instead_of_truncating(self):
        for field in ("overrides", "target_aims"):
            with self.subTest(field=field):
                response = self.upgrade("routility_value", settings={field: {"1": "1.25"}})
                self.assertEqual(response.status_code, 400)
        response = self.combo("routility_value", combo_max_item_value="1.25")
        self.assertEqual(response.status_code, 400)


class SavedLimits(unittest.TestCase):
    def test_explicit_unlimited_limits_survive_partial_setup_settings(self):
        clean = server._validated_pricing_inputs(
            {"max_target_value": None, "combo_max_item_value": None}, "routility_usd")
        self.assertEqual(clean, {"max_target_value": None, "combo_max_item_value": None})

    def test_normalization_legacy_basis_limit_wins_over_global_rolimons_default(self):
        cfg = {"finders": {"upgrade": {"max_target_value": 60000}},
               "pricing": {"basis_inputs": {"rolimons_value": {"max_target_value": "5000"}}}}
        self.assertEqual(pricing.normalize_basis_inputs(cfg, "rolimons_value")["upgrade"]["max_target_value"], "5000")

    def test_setup_retains_legacy_maximum_and_rejects_fractional_point_targets(self):
        saved = server._setup_data({"version": 6, "pricing_inputs": {
            "routility_value": {"max_target_value": "5000"}}})
        self.assertEqual(saved["pricing_inputs"]["routility_value"]["max_target_value"], "5000")
        with self.assertRaises(ValueError):
            server._validated_pricing_inputs({"combo_targets": {"2": "1.25"}}, "routility_value")

    def test_normalization_preserves_provider_saved_limit_without_legacy_leak(self):
        cfg = {"finders": {"upgrade": {"max_target_value": 60000}},
               "pricing": {"basis_inputs": {
                   "routility_usd": {"upgrade": {"max_target_value": "12.50"}},
                   "routility_value": {"max_target_value": "5000"}}}}
        self.assertEqual(pricing.normalize_basis_inputs(cfg, "routility_usd")["upgrade"]["max_target_value"], "12.50")
        self.assertEqual(pricing.normalize_basis_inputs(cfg, "routility_value")["upgrade"]["max_target_value"], "5000")
        self.assertEqual(cfg["pricing"]["basis_inputs"]["routility_usd"]["upgrade"]["max_target_value"], "12.50")


if __name__ == "__main__":
    unittest.main()
