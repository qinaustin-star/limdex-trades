"""wizard-slim backend: combo market-pool (valued items only) + upgrade overrides."""
import os
import json
import shutil
import subprocess
import tempfile
import unittest
from copy import deepcopy
from decimal import Decimal
from unittest import mock

from webui import server as srv


def _stub_ctx(details, combo=None):
    class C:
        def get_rolimons_fetch_error(self):
            return None

        def fetch_rolimons_item_details(self):
            return details
    return {"client": C(),
            "cfg": {"finders": {"upgrade": {}, "combo": combo or {}}}}


# V3 layout: 0 name, 1 acronym, 2 rap, 3 value, 4?, 5 demand, 6 trend, 7 projected ...
# rows padded to 8 slots like real V3 payloads
def _row(name, acr, rap, val, demand=-1):
    return [name, acr, rap, val, -1, demand, -1, -1]

# REAL fetch_rolimons_item_details output is the FLAT merged dict
# {asset_id_str: [name, acr, rap, value, ?, demand, trend, projected]} —
# not an {'assets':..,'bundles':..} wrapper. Regression guard for the
# empty-pool bug this fixture shape once hid.
_DETAILS = {"101": _row("Alpha", "ALP", 100, 250, demand=3),
            "102": _row("Beta", "BET", 90, -1),    # unvalued: rap-only -> excluded
            "103": _row("Gamma", "GAM", 50, 100, demand=1)}


class TestPricingCatalogRoutes(unittest.TestCase):
    def setUp(self):
        provider = mock.Mock()
        provider.catalog.return_value = {"items": {}, "fetched_at": 0,
                                         "stale": False, "revision": 0}
        patch = mock.patch.object(srv, "_routility_service", return_value=provider)
        patch.start()
        self.addCleanup(patch.stop)
        self.client = srv.create_app().test_client()

    def test_catalog_uses_bulk_cache_and_marks_usd_from_price_basis(self):
        service = mock.Mock()
        service.catalog.return_value = {"items": {
            "1": {"name": "A", "priceBasis": "usd", "value": None, "usd": 2},
            "2": {"name": "B", "priceBasis": "rap", "value": 20, "usd": 3},
        }, "fetched_at": 1, "stale": False, "revision": 4}
        with mock.patch.object(srv, "_routility_service", return_value=service):
            with mock.patch.object(srv, "_build_context", return_value=_stub_ctx({})):
                response = self.client.get("/api/pricing/catalog")
        self.assertEqual(response.status_code, 200)
        rows = response.get_json()["items"]
        self.assertTrue(rows["1"]["usd_eligible"])
        self.assertFalse(rows["2"]["usd_eligible"])
        self.assertNotIn("allowlist", response.get_json())
        service.catalog.assert_called_once_with()

    def test_users_preview_rows_include_item_specific_badges(self):
        details = {
            "1": ["Offered", "", 1, 2, 2, 2, 1, 1, 1],
            "2": ["Requested", "", 1, 2, 2, 2, 1, -1, 0],
        }
        client = mock.Mock()
        client.rolimons_item_values = details
        client._details_cache = (12, details)
        client.fetch_rolimons_item_details.return_value = details
        client.fetch_user_thumbnails.return_value = {}
        bot = mock.Mock(last_user_priority=[{"user_id": 7, "trade_types": ["T"]}],
                        _pricing_context_by_group={}, _avatars={})
        ctx = {"client": client, "bot": bot, "cfg": {}}
        service = mock.Mock()
        service.catalog.return_value = {"items": {"1": {"projected": True}},
                                        "fetched_at": 15, "stale": False}
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
                mock.patch.object(srv, "_routility_service", return_value=service), \
                mock.patch.object(srv.state, "load_trade_groups", return_value=[{
                    "name": "T", "offer": {"1": 1}, "require": {"2": 1}}]), \
                mock.patch.object(srv.state, "store_path", return_value="missing-item-names.json"), \
                mock.patch.object(srv.ccid_gate, "load_images_cache", return_value={}):
            response = self.client.get("/api/users/preview")
        trade = response.get_json()["preview"][0]["trades"][0]
        self.assertEqual(trade["offer"][0]["badges"], ["projected", "rare"])
        self.assertEqual(trade["required"][0]["badges"], [])
        service.catalog.assert_called_once_with()

    def test_pricing_catalog_exposes_merged_display_badges_and_freshness(self):
        details = {"1": ["A", "", 1, 2, 2, 2, 1, 1, 1]}
        ctx = _stub_ctx(details)
        ctx["client"].rolimons_item_values = details
        service = mock.Mock()
        service.catalog.return_value = {"items": {"1": {
            "priceBasis": "usd", "usd": Decimal("1.25"), "projected": True,
            "hyped": True, "hoarded": True, "ultra": True}},
            "fetched_at": 10, "stale": False, "revision": 4}
        with mock.patch.object(srv, "_routility_service", return_value=service), \
                mock.patch.object(srv, "_build_context", return_value=ctx):
            response = self.client.get("/api/pricing/catalog")
        data = response.get_json()
        self.assertEqual(data["item_badges"]["1"],
                         ["projected", "hyped", "hoarded", "ultra-rare"])
        self.assertEqual(data["routility_at"], 10)
        self.assertTrue(data["routility_available"])
        service.catalog.assert_called_once_with()

    def test_exclusions_find_provider_only_bundle_and_skip_selected_before_limit(self):
        ctx = _stub_ctx({})
        client = ctx["client"]
        client.fetch_thumbnails = mock.Mock(return_value={})
        face = "158380697314856"
        items = {str(i): {"name": "Face", "id": str(i)} for i in range(1, 21)}
        items[face] = {"id": face, "bundleId": face, "name": "Happy Face", "acr": "SSHF"}
        service = mock.Mock()
        service.catalog.return_value = {"items": items, "fetched_at": 10, "stale": False}
        skip = ",".join(str(i) for i in range(1, 21))
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
                mock.patch.object(srv.ccid_gate, "_load_images_cache", return_value={}), \
                mock.patch.object(srv, "_routility_service", return_value=service):
            index = self.client.get("/api/catalog/picker?exclusions=routility").get_json()["rows"]
            self.assertEqual(len(index), 21)
            self.assertEqual(index[-1]["id"], int(face))
            self.assertEqual(index[-1]["acronym"], "SSHF")
            self.assertNotIn("image_url", index[-1])
            merged = self.client.get("/api/catalog/picker?exclusions=finders").get_json()["rows"]
            self.assertEqual(index, merged)
            client.fetch_thumbnails.assert_not_called()
            response = self.client.get("/api/catalog/search?exclusions=routility&q=face&limit=1&skip=" + skip)
            row, = response.get_json()["rows"]
            self.assertEqual(row["id"], int(face))
            self.assertTrue(row["is_bundle"])
            client.fetch_thumbnails.assert_called_once_with([int(face)], bundle_ids={int(face)})
            lookup = self.client.post("/api/catalog/lookup?exclusions=routility", json={"ids": [face]})
            self.assertEqual(lookup.get_json()["rows"], [row])
            self.assertEqual(self.client.get("/api/catalog/search?q=face").get_json()["rows"], [])

    def test_catalog_search_and_lookup_decorate_rows_without_per_item_fetches(self):
        details = {"1": ["A", "", 1, 2, 2, 2, 1, 1, 0]}
        ctx = _stub_ctx(details)
        ctx["client"].rolimons_item_values = details
        ctx["client"].bundle_ids = set()
        ctx["client"].fetch_thumbnails = mock.Mock(return_value={})
        service = mock.Mock()
        service.catalog.return_value = {"items": {"1": {"hyped": True}},
                                        "fetched_at": 10, "stale": False,
                                        "revision": 1}
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
                mock.patch.object(srv.ccid_gate, "_load_images_cache", return_value={
                    "1": {"url": "https://img.test/1.png", "at": 9999999999}}), \
                mock.patch.object(srv.ccid_gate, "images_fresh", return_value=True), \
                mock.patch.object(srv, "_routility_service", return_value=service):
            search = self.client.get("/api/catalog/search?q=A")
            lookup = self.client.post("/api/catalog/lookup", json={"ids": [1]})
        self.assertEqual(search.get_json()["rows"][0]["badges"], ["projected", "hyped"])
        self.assertEqual(lookup.get_json()["rows"][0]["badges"], ["projected", "hyped"])
        self.assertEqual(service.catalog.call_count, 2)
        service.catalog.side_effect = srv.RoutilityUnavailable("offline")
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
                mock.patch.object(srv.ccid_gate, "_load_images_cache", return_value={
                    "1": {"url": "https://img.test/1.png", "at": 9999999999}}), \
                mock.patch.object(srv.ccid_gate, "images_fresh", return_value=True):
            fallback = self.client.get("/api/catalog/search?q=A")
        self.assertEqual(fallback.status_code, 200)
        self.assertEqual(fallback.get_json()["rows"][0]["badges"], ["projected"])

    def test_catalog_search_matches_routility_acronym_without_duplicate_rows(self):
        details = {"1": ["Canonical Name", "CAN", 1, 2, 2, 2, 1, 1, 0]}
        ctx = _stub_ctx(details)
        ctx["client"].rolimons_item_values = details
        ctx["client"].bundle_ids = set()
        ctx["client"].fetch_thumbnails = mock.Mock(return_value={})
        service = mock.Mock()
        service.catalog.return_value = {"items": {"1": {"acr": "XYZ"}},
                                        "fetched_at": 10, "stale": False}
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
                mock.patch.object(srv.ccid_gate, "_load_images_cache", return_value={}), \
                mock.patch.object(srv.ccid_gate, "images_fresh", return_value=False), \
                mock.patch.object(srv, "_routility_service", return_value=service):
            search = self.client.get("/api/catalog/search?q=xyz")
            lookup = self.client.post("/api/catalog/lookup", json={"ids": [1]})
        self.assertEqual([row["id"] for row in search.get_json()["rows"]], [1])
        self.assertEqual(search.get_json()["rows"][0]["search_aliases"], ["xyz"])
        self.assertEqual(lookup.get_json()["rows"][0]["search_aliases"], ["xyz"])

    def test_bundle_id_collision_does_not_attach_asset_alias(self):
        details = {"1": ["Bundle", "BUN", 1, 2, 2, 2, 1, 1, 0],
                   "2": ["Asset", "AST", 1, 2, 2, 2, 1, 1, 0]}
        ctx = _stub_ctx(details)
        ctx["client"].rolimons_item_values = details
        ctx["client"].bundle_ids = {1}
        ctx["client"].fetch_thumbnails = mock.Mock(return_value={})
        service = mock.Mock()
        service.catalog.return_value = {"items": {"1": {"acr": "XYZ"}, "2": {"acr": "XYZ"}}}
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
                mock.patch.object(srv.ccid_gate, "_load_images_cache", return_value={}), \
                mock.patch.object(srv, "_routility_service", return_value=service):
            rows = self.client.get("/api/catalog/search?q=xyz").get_json()["rows"]
            lookup = self.client.post("/api/catalog/lookup", json={"ids": [1, 1, 999]}).get_json()["rows"]
        self.assertEqual([row["id"] for row in rows], [2])
        self.assertEqual([row["id"] for row in lookup], [1])
        self.assertEqual(lookup[0]["search_aliases"], [])

    def test_exact_acronym_is_ranked_before_name_match_before_limit(self):
        details = {"1": ["XYZ decoration", "DEC", 1, 2, 2, 2, 1, 1, 0],
                   "2": ["Canonical Hat", "HAT", 1, 2, 2, 2, 1, 1, 0]}
        ctx = _stub_ctx(details)
        ctx["client"].rolimons_item_values = details
        ctx["client"].bundle_ids = set()
        ctx["client"].fetch_thumbnails = mock.Mock(return_value={})
        service = mock.Mock()
        service.catalog.return_value = {"items": {"2": {"acr": "XYZ"}}}
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
                mock.patch.object(srv.ccid_gate, "_load_images_cache", return_value={}), \
                mock.patch.object(srv, "_routility_service", return_value=service):
            rows = self.client.get("/api/catalog/search?q=xyz&limit=1").get_json()["rows"]
        self.assertEqual([row["id"] for row in rows], [2])

    def test_legacy_index_routes_are_gone(self):
        for path, method in (("/api/pricing/usd-index", "get"),
                             ("/api/pricing/usd-index/refresh", "post"),
                             ("/api/pricing/usd-index/cancel", "post")):
            response = getattr(self.client, method)(path, json={"confirm": True, "revision": 0})
            self.assertEqual(response.status_code, 404, path)

    def test_settings_no_longer_renders_allowlist_maintenance_controls(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        for obsolete in ("usdIndexStatus", "usdIndexRefresh", "usdIndexStop",
                         "confirmUsdIndexRefresh", "refreshUsdIndexStatus"):
            self.assertNotIn(obsolete, body)


class TestPricingSaveSchema(unittest.TestCase):
    def test_v6_saves_keep_only_basis_inputs_and_known_fields(self):
        clean = srv._setup_data({"version":6,"display_value_basis":"routility_value",
            "active_generation_basis":"routility_usd","pricing_inputs":{
                "routility_usd":{"selected":["101"],"overrides":{"101":"175.50"},
                    "combo_targets":{"2":"0.003"},"combo_targets_by_item":{},
                    "combo_max_item_value":"18.25","target_aims":{"202":"12.50"},
                    "upgrade":{"max_target_value":"200.00"},"ran_upgrades":True,
                    "queue":["injected"],"generation_prices":{"1":"0.01"}}},
            "queue":["injected"],"credentials":{"token":"secret"}})
        self.assertEqual(clean["pricing_inputs"]["routility_usd"]["overrides"],{"101":"175.50"})
        self.assertNotIn("queue", clean)
        self.assertNotIn("generation_prices", clean["pricing_inputs"]["routility_usd"])
        self.assertNotIn("credentials", clean)

    def test_v6_rejects_unknown_basis_and_non_decimal_override(self):
        with self.assertRaises(ValueError):
            srv._setup_data({"version":6,"pricing_inputs":{"future":{"overrides":{}}}})
        with self.assertRaises(ValueError):
            srv._setup_data({"version":6,"pricing_inputs":{"routility_usd":{"overrides":{"1":"NaN"}}}})
        with self.assertRaises(ValueError):
            srv._setup_data({"version":6,"pricing_inputs":{"rolimons_value":{"upgrade":{"robux":-1}}}})
        with self.assertRaises(ValueError):
            srv._setup_data({"version":6,"pricing_inputs":{"rolimons_value":{"upgrade":{"upgrade_targets":{"3_items":"oops"}}}}})


class TestPricingLocalAssets(unittest.TestCase):
    def test_root_references_only_bundled_pricing_icons(self):
        from pathlib import Path
        root=Path(__file__).resolve().parents[1]
        response=srv.create_app().test_client().get("/")
        self.assertEqual(response.status_code,200)
        body=response.get_data(as_text=True)
        for asset in ("rolimons.svg","routility.png","usd.svg"):
            self.assertTrue((root/"webui"/"static"/asset).is_file(),asset)
        self.assertNotIn("https://routility.io/icons/logo-90.png",body)


class TestQueuePricingContext(unittest.TestCase):
    def test_context_is_separate_from_unchanged_sender_groups(self):
        entry={"path":"upgrade","group_name":"UpA1",
               "payload":{"give_ids":[101,101],"get_id":202,"robux_added":100},
               "generation":{"basis":"routility_usd","unit":"usd",
                             "conversion":{"enabled":True,"usd_per_1000":"1.25"},
                             "pricing":{"effective_prices":{"101":"3.00","202":"7.00"}}}}
        expected=srv._queue_to_groups([entry])
        context={}
        actual=srv._queue_to_groups([entry],context)
        self.assertEqual(actual,expected)
        self.assertEqual(actual[0]["offer"],{"101":2})
        self.assertEqual(actual[0]["require"],{"202":1})
        self.assertEqual(actual[0]["offer_robux"],100)
        self.assertIn(actual[0]["name"],context)
        self.assertEqual(context[actual[0]["name"]]["generation"],entry["generation"])

    def test_usd_totals_never_omit_missing_items_or_unconverted_robux(self):
        total=srv._pricing_total({"101":"1.25","202":"2.00"},{"101":2,"202":1},0,{
            "enabled":False,"usd_per_1000":"1.00"})
        self.assertEqual(total,"4.50")
        self.assertIsNone(srv._pricing_total({"101":"1.25"},{"101":1,"202":1},0,{
            "enabled":True,"usd_per_1000":"1.00"}))
        self.assertIsNone(srv._pricing_total({"101":"1.25"},{"101":1},100,{
            "enabled":False,"usd_per_1000":"1.00"}))
        self.assertEqual(srv._pricing_total({"101":"1.25"},{"101":1},100,{
            "enabled":True,"usd_per_1000":"1.00"}),"1.35")

    def test_runtime_context_keeps_generation_and_freezes_current_usd(self):
        groups=[{"name":"UpA1","offer":{"101":2},"require":{"202":1},
                 "offer_robux":100,"require_robux":0}]
        context={"UpA1":{"generation":{"basis":"routility_value",
                 "pricing":{"effective_prices":{"101":"90"}}}}}
        snapshot=srv._attach_runtime_pricing(context,groups,"routility_usd",
            {"101":"1.00","202":"2.50"},{"101":"1.10","202":None},
            {"enabled":True,"usd_per_1000":"1.00"})
        self.assertEqual(snapshot["UpA1"]["generation"],context["UpA1"]["generation"])
        self.assertEqual(snapshot["UpA1"]["offer_usd"],"2.30")
        self.assertIsNone(snapshot["UpA1"]["request_usd"])
        self.assertFalse(snapshot["UpA1"]["usd_complete"])


class TestFetchInstancesJs(unittest.TestCase):
    def test_gate_instance_envelope_is_not_treated_as_a_saved_setup(self):
        node=shutil.which("node")
        if not node:
            self.skipTest("node runtime not installed")
        with open(os.path.join(os.path.dirname(__file__),"..","webui","templates","index.html"),encoding="utf-8") as fh:
            src=fh.read()
        function=TestGenerationSummaryJs._extract_fn(src,"fetchInstances")
        function="async "+function
        harness="""
const PricingState=require(%s); const state={userId:123};
const toast=()=>{}; const fetch=async()=>({ok:true,json:async()=>({instances:[{asset_id:9}]})});
%s
fetchInstances(true).then(rows=>{if(rows.length!==1||rows[0].asset_id!==9)process.exit(1)});
"""%(json.dumps(os.path.abspath(os.path.join(os.path.dirname(__file__),"..","webui","static","pricing-state.js"))),function)
        result=subprocess.run([node,"-e",harness],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)


class TestComboMarketPool(unittest.TestCase):
    def setUp(self):
        srv._ctx.clear()
        self.app = srv.create_app().test_client()
        naming_service=mock.Mock()
        naming_service.catalog.return_value={'items':{}}
        naming_patch=mock.patch.object(srv,'_routility_service',return_value=naming_service)
        naming_patch.start();self.addCleanup(naming_patch.stop)

    def tearDown(self):
        srv._ctx.clear()

    def test_downgrade_naming_uses_rolimons_then_routility_and_survives_missing_quotes(self):
        details=deepcopy(_DETAILS)
        service=mock.Mock()
        service.catalog.return_value={'items':{'102':{'id':'102','acr':'RT'}}}
        ctx=_stub_ctx(details)
        with mock.patch.object(srv,'_build_context',return_value=ctx),mock.patch.object(srv,'_routility_service',return_value=service):
            result=self.app.post('/api/combo/generate',json={'anchor_asset_id':'102','targets':{'2':'350'}}).get_json()
            self.assertEqual(result['results'][0]['group_name'],'DownBET1')
            service.catalog.assert_not_called()
            details['102'][1]=''
            result=self.app.post('/api/combo/generate',json={'anchor_asset_id':'102','targets':{'2':'350'}}).get_json()
            self.assertEqual(result['results'][0]['group_name'],'DownRT1')
            service.catalog.side_effect=srv.RoutilityUnavailable('offline')
            result=self.app.post('/api/combo/generate',json={'anchor_asset_id':'102','targets':{'2':'350'}}).get_json()
            self.assertEqual(result['results'][0]['group_name'],'DownBeta1')

    def _post(self, combo=None, targets=None, anchor="102"):
        with mock.patch.object(srv, "_build_context",
                               return_value=_stub_ctx(_DETAILS, combo)):
            return self.app.post("/api/combo/generate",
                                 json={"anchor_asset_id": anchor,
                                       "targets": targets or {"2": "350"}})

    def test_no_anchor_400(self):
        r = self.app.post("/api/combo/generate", json={"targets": {"2": "350"}})
        self.assertEqual(r.status_code, 400)

    def test_market_pool_values_only(self):
        called = {}
        real = srv.combo_finder.generate_combos
        def spy(items, *a, **k):
            called["items"] = items
            return real(items, *a, **k)
        with mock.patch.object(srv.combo_finder, "generate_combos", side_effect=spy):
            r = self._post(targets={"2": "350"})       # anchor=Beta(unvalued): fine
        self.assertEqual(r.status_code, 200)
        results = r.get_json()["results"]
        self.assertTrue(results)                        # Alpha(250)+Gamma(100)=350
        self.assertTrue(all(x["base_id"] == 102 for x in results))
        self.assertTrue(all(x["group_name"].startswith("DownBET") for x in results))
        ids = sorted(i["id"] for i in called["items"])
        self.assertEqual(ids, [101, 103])               # 102 unvalued AND is the anchor
        self.assertTrue(all(i["value_typed"] > 0 for i in called["items"]))

    def test_rap_never_substituted(self):
        called = {}
        def spy(items, *a, **k):
            called["ids"] = [i["id"] for i in items]
            return []
        with mock.patch.object(srv.combo_finder, "generate_combos", side_effect=spy):
            self._post(anchor="101")                    # anchor Alpha -> Beta stays out
        self.assertNotIn(102, called["ids"])              # Beta has RAP 90 but no value

    def test_posted_items_ignored(self):
        called = {}
        def spy(items, *a, **k):
            called["n"] = len(items)
            return []
        with mock.patch.object(srv, "_build_context",
                               return_value=_stub_ctx(_DETAILS)), \
             mock.patch.object(srv.combo_finder, "generate_combos", side_effect=spy):
            r = self.app.post("/api/combo/generate", json={
                "anchor_asset_id": "103",
                "items": [{"id": "garbage"}], "targets": {}})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(called["n"], 1)                  # market pool minus anchor(103) minus unvalued(102) -> [101]

    def test_config_filters_wired(self):
        captured = {}
        def spy(items, *a, **k):
            captured.update(k)
            return []
        with mock.patch.object(srv.combo_finder, "generate_combos", side_effect=spy):
            self._post(combo={"blacklisted_ids": [101], "max_item_value": 5000,
                              "exclude_bundles": True})
        self.assertEqual(captured["blacklisted_ids"], [101])
        self.assertEqual(captured["max_item_value"], 5000)
        self.assertTrue(captured["exclude_bundles"])

    def test_numeric_string_max_item_value_coerced(self):
        # Regression: settings editor once saved 70000 as TEXT; int > str
        # crashed every generate. Route must coerce before the finder.
        captured = {}
        def spy(items, *a, **k):
            captured["miv"] = k.get("max_item_value")
            return []
        with mock.patch.object(srv.combo_finder, "generate_combos", side_effect=spy):
            self._post(combo={"max_item_value": "70000"})
        self.assertEqual(captured["miv"], 70000)
        self.assertIsInstance(captured["miv"], int)

    def test_no_valued_items_502(self):
        with mock.patch.object(srv, "_build_context",
                               return_value=_stub_ctx({})):
            r = self.app.post("/api/combo/generate", json={"anchor_asset_id": "101",
                                                           "targets": {}})
        self.assertEqual(r.status_code, 502)

    def test_overpay_positive_when_combo_exceeds_anchor(self):
        # User convention (matches upgrades): overpay = (combo - anchor)/anchor,
        # POSITIVE whenever the received combo outvalues the given anchor.
        details = dict(_DETAILS)
        details["104"] = _row("Delta", "DEL", 60, 250, demand=1)   # valued anchor
        with mock.patch.object(srv, "_build_context",
                               return_value=_stub_ctx(details)):
            r = self.app.post("/api/combo/generate",
                              json={"anchor_asset_id": "104",
                                    "targets": {"2": "350"}})      # Alpha+Gamma
        first = r.get_json()["results"][0]
        self.assertEqual(first["anchor_value"], 250)
        self.assertAlmostEqual(first["overpay_pct"], (350 - 250) / 250)

    def test_unvalued_anchor_overpay_uses_rap(self):
        # User spec: anchors with no Rolimons value (-1, e.g. projected) must
        # still get an overpay % - fall back to the anchor's RAP.
        details = dict(_DETAILS)
        details["104"] = _row("Delta", "DEL", 250, -1, demand=1)   # unvalued anchor
        with mock.patch.object(srv, "_build_context",
                               return_value=_stub_ctx(details)):
            r = self.app.post("/api/combo/generate",
                              json={"anchor_asset_id": "104",
                                    "targets": {"2": "350"}})      # Alpha+Gamma
        first = r.get_json()["results"][0]
        self.assertEqual(first["anchor_value"], 250)
        self.assertAlmostEqual(first["overpay_pct"], (350 - 250) / 250)

    def test_results_carry_give_rap_and_avg_demand(self):
        r = self._post(targets={"2": "350"})
        results = r.get_json()["results"]
        self.assertTrue(results)
        first = results[0]
        self.assertEqual(first["give_rap"], 90)
        self.assertEqual(first["get_rap"], 150)    # Alpha 100 + Gamma 50
        self.assertTrue(first["anchor_is_rap_only"])
        self.assertEqual(first["avg_demand"], 2)   # (3 + 1) / 2

    def test_fractional_average_demand_is_not_rounded_to_a_whole_rating(self):
        details=deepcopy(_DETAILS)
        details['103'][5]=2
        with mock.patch.object(srv,'_build_context',return_value=_stub_ctx(details)):
            response=self.app.post('/api/combo/generate',json={'anchor_asset_id':'102','targets':{'2':'350'}})
        self.assertEqual(response.status_code,200,response.get_json())
        self.assertEqual(response.get_json()['results'][0]['avg_demand'],2.5)

    def test_routility_value_generation_uses_catalog_only(self):
        service = mock.Mock()
        service.catalog.return_value = {"items": {
            "101": {"value": 100, "usd": 2},
            "102": {"value": 150, "usd": 3},
            "103": {"value": 150, "usd": 4},
        }, "fetched_at": 10, "revision": 2, "stale": False}
        with mock.patch.object(srv, "_build_context", return_value=_stub_ctx(
                _DETAILS, {"include_unassigned_demand": True})), \
                mock.patch.object(srv, "_routility_service", return_value=service):
            response = self.app.post("/api/combo/generate", json={
                "anchor_asset_id": "101", "basis": "routility_value",
                "targets": {"2": "300"}})
        self.assertEqual(response.status_code, 200, response.get_json())
        result = response.get_json()["results"][0]
        self.assertEqual(result["item_ids"], [102, 102])
        self.assertEqual(result["generation"]["basis"], "routility_value")
        service.catalog.assert_called_once_with(for_generation=True)
        service.allowlist_snapshot.assert_not_called()

    def test_invalid_generation_basis_is_rejected(self):
        response = self.app.post("/api/combo/generate", json={
            "anchor_asset_id": "101", "basis": "unknown", "targets": {}})
        self.assertEqual(response.status_code, 400)

    def test_combo_skips_exceptions_and_uses_fixed_levels_for_both_sources(self):
        details = {"101": _row("One off", "", 24500, 25000, 3),
                   "102": _row("Keep", "", 24500, 26000, 3),
                   "103": _row("Drop", "", 39000, 42000, 3)}
        service = mock.Mock()
        service.catalog.return_value = {
            "items": {i: {"value": row[3], "rap": row[2]} for i, row in details.items()},
            "fetched_at": 1, "revision": 1, "stale": False}
        for basis, section in (("rolimons_value", "drop_detection"),
                               ("routility_value", "routility_drop_detection")):
            for exceptions in ([], ["103"]):
                ctx = _stub_ctx(details, {"blacklisted_ids": [103], "whitelisted_ids": [102, 103]})
                ctx["cfg"][section] = {"enabled": True, "drop_whitelist": exceptions,
                                      "price_ranges": {"0-100000": 200}}
                with self.subTest(basis=basis, exceptions=exceptions), tempfile.TemporaryDirectory() as data, \
                     mock.patch.object(srv, "_build_context", return_value=ctx), \
                     mock.patch.object(srv, "_routility_service", return_value=service), \
                     mock.patch.object(srv.drop_detection, "data_dir", return_value=data), \
                     mock.patch.object(srv.drop_detection, "fetch_best_prices",
                                       return_value={102: 24500, 103: 39000}):
                    response = self.app.post("/api/combo/generate", json={
                        "anchor_asset_id": "101", "basis": basis, "targets": {"2": "68000"}})
                    self.assertEqual(response.status_code, 200, response.get_json())
                    self.assertEqual(ctx["client"].last_gen_drops, [] if exceptions else ["Drop"])
                    self.assertEqual(bool(response.get_json()["results"]), bool(exceptions))

    def test_repeated_receive_ids_sum_rap_each_time(self):
        r = self._post(targets={"2": "200"})
        results = r.get_json()["results"]
        self.assertTrue(results)
        first = results[0]
        self.assertEqual(first["item_ids"], [103, 103])
        self.assertEqual(first["give_rap"], 90)
        self.assertEqual(first["get_rap"], 100)

    def test_missing_anchor_rap_is_none_not_zero(self):
        with mock.patch.object(srv, "_build_context",
                               return_value=_stub_ctx(_DETAILS)):
            r = self.app.post("/api/combo/generate",
                              json={"anchor_asset_id": "999",
                                    "targets": {"2": "350"}})
        first = r.get_json()["results"][0]
        self.assertIsNone(first["give_rap"])
        self.assertFalse(first["anchor_is_rap_only"])
        self.assertEqual(first["get_rap"], 150)

    def test_group_names_unique_across_sizes(self):
        # Regression: ranks must run across the anchor's WHOLE set, not reset
        # per size (duplicate DownX1 names made the executor drop groups).
        details = dict(_DETAILS)
        details["104"] = _row("Delta", "DEL", 70, 200, demand=2)
        with mock.patch.object(srv, "_build_context",
                               return_value=_stub_ctx(details)):
            r = self.app.post("/api/combo/generate", json={
                "anchor_asset_id": "102",
                "targets": {"2": "350", "3": "450"}})   # 250+100 and 250+100+100
        names = [x["group_name"] for x in r.get_json()["results"]]
        self.assertTrue(names)
        self.assertEqual(len(names), len(set(names)))   # all unique
        self.assertEqual(names, sorted(names))          # sequential ranks

    def test_unassigned_demand_excluded_by_default(self):
        # Parity: original Downgrade Maker dropped demand -1 items unless
        # include_unassigned_demand was set.
        details = dict(_DETAILS)
        details["105"] = _row("Eps", "EPS", 80, 300, demand=-1)  # valued, no demand
        called = {}
        def spy(items, *a, **k):
            called["ids"] = [i["id"] for i in items]
            return []
        def run(combo_flag):
            with mock.patch.object(srv.combo_finder, "generate_combos", side_effect=spy), \
                 mock.patch.object(srv, "_build_context",
                                   return_value=_stub_ctx(details, combo_flag)):
                self.app.post("/api/combo/generate", json={
                    "anchor_asset_id": "102", "targets": {}})
        run({"include_unassigned_demand": False})
        self.assertNotIn(105, called["ids"])
        run({"include_unassigned_demand": True})
        self.assertIn(105, called["ids"])


class TestUpgradeOverrides(unittest.TestCase):
    def setUp(self):
        srv._ctx.clear()
        self.app = srv.create_app().test_client()

    def tearDown(self):
        srv._ctx.clear()

    def test_rolimons_upgrade_names_use_routility_only_when_rolimons_has_no_acronym(self):
        details=deepcopy(_DETAILS);ctx=_stub_ctx(details)
        ctx['client'].bundle_ids=set()
        service=mock.Mock();service.catalog.return_value={'items':{'103':{'id':'103','acr':'RT'}}}
        for acronym,name,expected in [('', 'UpGamma1','UpRT1'),('GAM','UpGAM1','UpGAM1')]:
            service.catalog.reset_mock();details['103'][1]=acronym
            generated={'get_id':103,'get_name':'Gamma','group_name':name}
            with mock.patch.object(srv,'_build_context',return_value=ctx),mock.patch.object(srv,'_routility_service',return_value=service),mock.patch.object(srv.upgrade_finder,'generate_upgrades',return_value=[generated]):
                response=self.app.post('/api/upgrade/generate',json={'user_id':7})
            self.assertEqual(response.status_code,200,response.get_json())
            self.assertEqual(response.get_json()['results'][0]['group_name'],expected)
            if acronym:service.catalog.assert_not_called()
        service.catalog.side_effect=srv.RoutilityUnavailable('offline')
        details['103'][1]=''
        generated={'get_id':103,'get_name':'Gamma','group_name':'UpGamma1'}
        with mock.patch.object(srv,'_build_context',return_value=ctx),mock.patch.object(srv,'_routility_service',return_value=service),mock.patch.object(srv.upgrade_finder,'generate_upgrades',return_value=[generated]):
            response=self.app.post('/api/upgrade/generate',json={'user_id':7})
        self.assertEqual(response.get_json()['results'][0]['group_name'],'UpGamma1')

    def test_overrides_threaded_to_finder(self):
        captured = {}
        def fake_generate(client, ucfg, uid, excluded_ccids=None, verbose=False,
                          value_overrides=None, generation=None, **kwargs):
            captured["vo"] = value_overrides
            return [{"group_name": "UpT1"}]
        ctx = _stub_ctx({})
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
             mock.patch.object(srv.upgrade_finder, "generate_upgrades",
                               side_effect=fake_generate):
            r = self.app.post("/api/upgrade/generate", json={
                "user_id": 7,
                "value_overrides": {"101": 5000}})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(captured["vo"], {"101": 5000})

    def test_routility_upgrade_captures_exact_basis_snapshot(self):
        captured = {}
        def fake_generate(client, ucfg, uid, **kwargs):
            captured.update(kwargs)
            return []
        service = mock.Mock()
        service.catalog.return_value = {"items": {
            "1": {"priceBasis": "usd", "value": 100, "usd": Decimal("1.25")}},
            "fetched_at": 10, "revision": 2}
        ctx = _stub_ctx({})
        ctx["cfg"]["pricing"] = {"robux_conversion": {"enabled": True,
                                                       "usd_per_1000": "3"}}
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
                mock.patch.object(srv, "_routility_service", return_value=service), \
                mock.patch.object(srv.upgrade_finder, "generate_upgrades",
                                  side_effect=fake_generate):
            response = self.app.post("/api/upgrade/generate", json={
                "user_id": 7, "basis": "routility_usd"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(captured["basis"], "routility_usd")
        self.assertEqual(captured["pricing_snapshot"]["prices"]["1"], Decimal("1.25"))
        self.assertEqual(captured["generation"]["pricing"]["classification_source"],
                         "routility_public_items.priceBasis")

class TestSendStartBridge(unittest.TestCase):
    """P1: queue entries -> trade_groups store before bot.start."""

    def setUp(self):
        srv._ctx.clear()
        self.app = srv.create_app().test_client()
        self.saved = None
        self.started = {}
        self.badge_details = {
            "101": ["A", "", 100, 250, 250, 3, 1, 1, 0],
            "102": ["B", "", 90, -1, -1, -1, -1, -1, 0],
            "103": ["C", "", 50, 100, 100, 1, -1, -1, 0],
        }
        self.client = mock.Mock()
        self.client.rolimons_item_values = self.badge_details
        self.client._details_cache = (10, self.badge_details)
        self.client.bundle_ids = {"999"}
        self.client.fetch_rolimons_item_details.return_value = self.badge_details
        self.service = mock.Mock()
        self.service.catalog.return_value = {"items": {
            "101": {"projected": True, "hyped": True},
            "102": {"hoarded": True}, "103": {"rare": True}},
            "fetched_at": 15, "stale": False, "revision": 1}

        started_ref = self.started

        class B:
            def __init__(self):
                import threading
                self._stop_event = threading.Event()

            def status(self):
                return {"running": False}

            def start(self, max_trades_sent=None, dry_run=False, prepare=None):
                if prepare:
                    prepare()
                started_ref["args"] = (max_trades_sent, dry_run)

            def set_pricing_context(self, context):
                started_ref["pricing"] = context

        self.bot = B()
        ctx = {"cfg": {"pricing": {}}, "client": self.client,
               "bot": self.bot, "log": []}
        self._p1 = mock.patch.object(srv, "_build_context", return_value=ctx)
        self._p1.start()
        self._p2 = mock.patch.object(srv.state, "load_queue", return_value=[
            {"path": "downgrade", "group_name": "DownBET1",
             "payload": {"anchor_asset_id": 102, "item_ids": [101, 103],
                         "size": 2, "total_value": 350}},
            {"path": "upgrade", "group_name": "UpT1",
             "payload": {"get_id": 555, "give_ids": [101, 102], "robux_added": 30}},
            {"path": "custom", "group_name": "HandMade",
             "payload": {"offer": {"201": 1}, "require": {"202": 1, "203": 2},
                         "offer_robux": 15}},
        ])
        self._p2.start()
        self._p3 = mock.patch.object(srv.state, "save_trade_groups",
                                     side_effect=lambda g: setattr(self, "saved", g))
        self._p3.start()
        self._p4 = mock.patch.object(srv, "_routility_service", return_value=self.service)
        self._p4.start()

    def tearDown(self):
        self._p4.stop(); self._p3.stop(); self._p2.stop(); self._p1.stop(); srv._ctx.clear()

    def test_queue_converts_to_groups_and_starts(self):
        r = self.app.post("/api/send/start", json={"dry_run": True, "max_trades_sent": 5})
        self.assertEqual(r.get_json(), {"ok": True, "groups": 3})
        down, up, custom = self.saved
        self.assertEqual(down, {"name": "DownBET1",
                                "offer": {"102": 1},
                                "require": {"101": 1, "103": 1},
                                "offer_robux": 0, "require_robux": 0})
        self.assertEqual(up, {"name": "UpT1",
                              "offer": {"101": 1, "102": 1},
                              "require": {"555": 1},
                              "offer_robux": 30, "require_robux": 0})
        self.assertEqual(custom, {"name": "HandMade",
                                  "offer": {"201": 1},
                                  "require": {"202": 1, "203": 2},
                                  "offer_robux": 15, "require_robux": 0})
        self.assertEqual(self.started["args"], (5, True))

    def test_send_start_freezes_recipe_scoped_badges_in_separate_context(self):
        r = self.app.post("/api/send/start", json={"dry_run": True})
        self.assertEqual(r.status_code, 200)
        down = self.started["pricing"]["DownBET1"]["item_badges"]
        self.assertEqual(down, {"101": ["projected", "hyped"],
                                "102": ["hoarded"], "103": ["rare"]})
        self.assertEqual(self.started["pricing"]["UpT1"]["item_badges"], {
            "101": ["projected", "hyped"], "102": ["hoarded"], "555": []})
        self.assertEqual(self.started["pricing"]["HandMade"]["item_badges"], {
            "201": [], "202": [], "203": []})
        self.assertEqual(self.saved[0]["require"], {"101": 1, "103": 1})
        self.service.catalog.assert_called_once_with(stop_check=self.bot._stop_event.is_set)

    def test_pricing_source_tag_does_not_change_recipe_or_group(self):
        from core.naming import parse_trade_group
        entry = {"path": "upgrade", "group_name": "UpSTF1",
                 "payload": {"get_id": 2, "give_ids": [1, 1], "robux_added": 30},
                 "generation": {"basis": "routility_usd", "unit": "usd"}}
        group = srv._queue_to_groups([entry])[0]
        self.assertIn("RT-USD", group["name"])
        self.assertEqual(parse_trade_group(group["name"]), parse_trade_group("UpSTF1"))
        self.assertEqual(group["offer"], {"1": 2})
        self.assertEqual(group["require"], {"2": 1})
        self.assertEqual(group["offer_robux"], 30)


if __name__ == "__main__":
    unittest.main()

class TestConfigFullDuplex(unittest.TestCase):
    """GET ?full=1 unmasked; POST credentials empty=unchanged + force rebuild."""
    def setUp(self):
        import shutil
        import tempfile
        from core import config as core_config
        srv._ctx.clear()
        self._tmp = tempfile.mkdtemp()
        self._p1 = mock.patch.object(core_config, "data_dir", lambda: self._tmp)
        self._p1.start()
        self.cfg = {
            "credentials": {"roblox_cookie": "REAL-COOKIE", "opt_secret": "TOTP",
                            "roblox_cloud_api_key": "KEY"},
            "rolimons": {"roli_data": "RD", "roli_verification": "RV"},
            "app": {"user_id": 1234567890},
            "trading_limits": {"only_one_trade_per_tradegroup": True, "max_trades_sent": 80},
            "delays": {}, "filters": {}, "finders": {"upgrade": {}, "combo": {}},
            "discord": {"webhook_url": ""}, "schema_version": 1,
        }
        self.build_calls = []
        def _fake_build(force=False):
            self.build_calls.append(force)
            class B:
                def status(self):
                    return {"running": False}
            return {"cfg": self.cfg, "client": None, "bot": B(), "log": []}
        self._p2 = mock.patch.object(srv, "_build_context", side_effect=_fake_build)
        self._p2.start()
        self.app = srv.create_app().test_client()

    def tearDown(self):
        import shutil
        self._p2.stop(); self._p1.stop(); srv._ctx.clear()
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_full_returns_real_values(self):
        r = self.app.get("/api/config?full=1")
        self.assertEqual(r.get_json()["credentials"]["roblox_cookie"], "REAL-COOKIE")

    def test_masked_by_default(self):
        r = self.app.get("/api/config")
        self.assertEqual(r.get_json()["credentials"]["roblox_cookie"], "\u2022" * 8)

    def test_post_credentials_empty_leaves_unchanged_and_forces_rebuild(self):
        r = self.app.post("/api/config",
                          json={"credentials": {"roblox_cookie": "", "opt_secret": "NEWTOTP"}})
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(self.cfg["credentials"]["roblox_cookie"], "REAL-COOKIE")
        self.assertEqual(self.cfg["credentials"]["opt_secret"], "NEWTOTP")
        self.assertIn(True, self.build_calls)

    def test_post_noncred_section_no_extra_force(self):
        before = len(self.build_calls)
        r = self.app.post("/api/config", json={"trading_limits": {"max_trades_sent": 99}})
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(self.cfg["trading_limits"]["max_trades_sent"], 99)
        self.assertNotIn(True, self.build_calls)
        self.assertGreater(len(self.build_calls), before)


class TestQueueWrapper(unittest.TestCase):
    """GET /api/queue returns {"queue": [...]} wrapper; staging is in-memory."""

    def setUp(self):
        srv._ctx.clear()
        srv.state._queue.clear()
        srv.state._queue_contributions.clear()
        self.app = srv.create_app().test_client()

    def tearDown(self):
        srv._ctx.clear()
        srv.state._queue.clear()
        srv.state._queue_contributions.clear()

    def test_post_then_get_roundtrip_wrapped(self):
        entry = {"path": "downgrade", "group_name": "DownBET1", "detail": "x"}
        r = self.app.post("/api/queue", json={"queue": [entry]})
        self.assertEqual(r.status_code, 200)
        g = self.app.get("/api/queue")
        body = g.get_json()
        self.assertEqual(body["queue"], [entry])
        self.assertEqual(body["contributions"], [])
        self.assertIsInstance(body["revision"], int)

    def test_contribution_staging_is_atomic_and_checks_revision(self):
        entry = {"path": "upgrade", "group_name": "UpA1",
                 "payload": {"give_ids": [1, 1], "get_id": 2, "robux_added": 5},
                 "generation": {"basis": "routility_usd", "unit": "usd"}}
        rev = self.app.get("/api/queue").get_json()["revision"]
        saved = self.app.post("/api/queue", json={"contributions": [entry], "revision": rev})
        self.assertEqual(saved.status_code, 200)
        visible = self.app.get("/api/queue").get_json()
        self.assertEqual(visible["queue"], [entry])
        self.assertEqual(visible["contributions"], [entry])
        stale = self.app.post("/api/queue", json={"contributions": [], "revision": rev})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.app.get("/api/queue").get_json()["contributions"], [entry])

    def test_bad_body_400_unchanged(self):
        r = self.app.post("/api/queue", json={"queue": "nope"})
        self.assertEqual(r.status_code, 400)


class TestScopedExclusionToggle(unittest.TestCase):
    """POST /api/gate/exclusion routes into the right session set."""

    def setUp(self):
        from core import state
        state.clear_session_exclusions()
        srv._ctx.clear()
        self.app = srv.create_app().test_client()
        self._offline_catalog = mock.patch.object(
            srv, "_routility_service", side_effect=srv.RoutilityUnavailable("offline"))
        self._offline_catalog.start()

    def tearDown(self):
        from core import state
        state.clear_session_exclusions()
        srv._ctx.clear()
        srv._last_gate_instances.clear()
        self._offline_catalog.stop()

    def test_gate_rows_merge_cached_provider_badges(self):
        details = {"1": ["A", "", 1, 2, 2, 2, 1, 1, 1]}
        ctx = _AttrsCtx(details)
        ctx.client.rolimons_item_values = details
        service = mock.Mock()
        service.catalog.return_value = {"items": {"1": {
            "projected": True, "rare": True, "ultra": True}},
            "fetched_at": 20, "stale": False}
        instances = [{"asset_id": "1", "ccid": "c1", "is_on_hold": False}]
        with mock.patch.object(srv, "_build_context", return_value=ctx.ctx), \
                mock.patch.object(srv.ccid_gate, "fetch_instances", return_value=instances), \
                mock.patch.object(srv, "_routility_service", return_value=service):
            response = self.app.get("/api/gate?user_id=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["instances"][0]["badges"],
                         ["projected", "ultra-rare"])
        service.catalog.assert_called_once_with()

    def test_scope_hard_and_upgrade_and_ccid_list(self):
        r = self.app.post("/api/gate/exclusion",
                          json={"ccids": ["a", "b"], "excluded": True, "scope": "upgrade"})
        self.assertEqual(r.get_json(), {"ok": True})
        from core import state
        self.assertEqual(state.session_upgrade_ccids, {"a", "b"})
        r = self.app.post("/api/gate/exclusion",
                          json={"ccid": "c", "excluded": True})   # default scope=hard
        self.assertEqual(r.get_json(), {"ok": True})
        self.assertEqual(state.session_hard_ccids, {"c"})
        r = self.app.post("/api/gate/exclusion",
                          json={"ccids": ["a"], "excluded": False, "scope": "upgrade"})
        self.assertEqual(state.session_upgrade_ccids, {"b"})

    def test_hard_toggle_tracks_hold_included_for_held_copies(self):
        from core import state
        srv._last_gate_instances.extend([{"ccid": "h1", "is_on_hold": True},
                                         {"ccid": "n1", "is_on_hold": False}])
        # un-X a held copy -> explicitly hold-included
        self.app.post("/api/gate/exclusion", json={"ccid": "h1", "excluded": False})
        self.assertIn("h1", state.session_hold_included)
        # re-X -> hold_included revoked
        self.app.post("/api/gate/exclusion", json={"ccid": "h1", "excluded": True})
        self.assertNotIn("h1", state.session_hold_included)
        # un-X a NON-held copy -> never enters hold_included
        self.app.post("/api/gate/exclusion", json={"ccid": "n1", "excluded": False})
        self.assertNotIn("n1", state.session_hold_included)

    def test_gate_fetch_pre_Xes_held_copies_unless_hold_included(self):
        from core import state
        ctx = _AttrsCtx({})
        insts = [{"ccid": "h1", "is_on_hold": True},
                 {"ccid": "n1", "is_on_hold": False}]
        with mock.patch.object(srv, "_build_context", return_value=ctx.ctx), \
             mock.patch.object(srv.ccid_gate, "fetch_instances", return_value=insts):
            r = self.app.get("/api/gate?user_id=1")
        self.assertEqual(r.status_code, 200)
        flags = {i["ccid"]: i["hard_excluded"] for i in r.get_json()["instances"]}
        self.assertTrue(flags["h1"])     # held copy auto-Xed with clock
        self.assertFalse(flags["n1"])
        self.assertIn("h1", state.session_hard_ccids)
        # un-X -> refetch keeps it un-Xed (hold_included remembered)
        self.app.post("/api/gate/exclusion", json={"ccid": "h1", "excluded": False})
        with mock.patch.object(srv, "_build_context", return_value=ctx.ctx), \
             mock.patch.object(srv.ccid_gate, "fetch_instances", return_value=insts):
            r = self.app.get("/api/gate?user_id=1")
        flags = {i["ccid"]: i["hard_excluded"] for i in r.get_json()["instances"]}
        self.assertFalse(flags["h1"])

    def test_upgrade_toggle_tracks_hold_included_for_held_copies(self):
        from core import state
        srv._last_gate_instances.extend([{"ccid": "h1", "is_on_hold": True},
                                         {"ccid": "n1", "is_on_hold": False}])
        # un-X a held copy for upgrades -> upgrade hold-included
        self.app.post("/api/gate/exclusion",
                      json={"ccid": "h1", "excluded": False, "scope": "upgrade"})
        self.assertIn("h1", state.session_upgrade_hold_included)
        # re-X -> revoked
        self.app.post("/api/gate/exclusion",
                      json={"ccid": "h1", "excluded": True, "scope": "upgrade"})
        self.assertNotIn("h1", state.session_upgrade_hold_included)
        # un-X a NON-held copy -> never enters the upgrade hold set
        self.app.post("/api/gate/exclusion",
                      json={"ccid": "n1", "excluded": False, "scope": "upgrade"})
        self.assertNotIn("n1", state.session_upgrade_hold_included)
        # hard and upgrade include sets stay independent
        self.assertNotIn("h1", state.session_hold_included)

    def test_upgrade_fetch_pre_Xes_held_copies_unless_reincluded(self):
        from core import state
        ctx = _AttrsCtx({})
        insts = [{"ccid": "h1", "is_on_hold": True},
                 {"ccid": "n1", "is_on_hold": False}]
        with mock.patch.object(srv, "_build_context", return_value=ctx.ctx), \
             mock.patch.object(srv.ccid_gate, "fetch_instances", return_value=insts):
            r = self.app.get("/api/gate?user_id=1")
        self.assertEqual(r.status_code, 200)
        flags = {i["ccid"]: i["upgrade_excluded"] for i in r.get_json()["instances"]}
        self.assertTrue(flags["h1"])     # held copy starts Xed for upgrades
        self.assertFalse(flags["n1"])
        self.assertEqual(state.session_upgrade_ccids, set())   # not a manual X
        # un-X -> refetch keeps it un-Xed for upgrades
        self.app.post("/api/gate/exclusion",
                      json={"ccid": "h1", "excluded": False, "scope": "upgrade"})
        with mock.patch.object(srv, "_build_context", return_value=ctx.ctx), \
             mock.patch.object(srv.ccid_gate, "fetch_instances", return_value=insts):
            r = self.app.get("/api/gate?user_id=1")
        flags = {i["ccid"]: i["upgrade_excluded"] for i in r.get_json()["instances"]}
        self.assertFalse(flags["h1"])
        # re-X -> back to excluded
        self.app.post("/api/gate/exclusion",
                      json={"ccid": "h1", "excluded": True, "scope": "upgrade"})
        with mock.patch.object(srv, "_build_context", return_value=ctx.ctx), \
             mock.patch.object(srv.ccid_gate, "fetch_instances", return_value=insts):
            r = self.app.get("/api/gate?user_id=1")
        flags = {i["ccid"]: i["upgrade_excluded"] for i in r.get_json()["instances"]}
        self.assertTrue(flags["h1"])

    def test_upgrade_generate_excludes_held_unless_reincluded(self):
        from core import state
        srv._last_gate_instances.extend([{"ccid": "h1", "is_on_hold": True},
                                         {"ccid": "n1", "is_on_hold": False}])
        ctx = _AttrsCtx({})
        seen = {}

        def spy(client, ucfg, user_id, excluded_ccids=None, value_overrides=None,
                generation=None):
            seen["excluded"] = set(excluded_ccids or [])
            return []

        with mock.patch.object(srv, "_build_context", return_value=ctx.ctx), \
             mock.patch.object(srv.upgrade_finder, "generate_upgrades",
                               side_effect=spy):
            self.app.post("/api/upgrade/generate", json={"user_id": 1})
            self.assertEqual(seen["excluded"], {"h1"})   # held copy dropped
            # un-X for upgrades -> generation includes it again
            self.app.post("/api/gate/exclusion",
                          json={"ccid": "h1", "excluded": False, "scope": "upgrade"})
            self.app.post("/api/upgrade/generate", json={"user_id": 1})
            self.assertEqual(seen["excluded"], set())

class _AttrsCtx:
    """_build_context stub whose fake client carries bundle_ids / gen stashes."""
    def __init__(self, details, combo=None, upgrade=None, dd=None,
                 bundle_ids=None, last_gen_drops=None, last_gen_bundles=None):
        self.client = self._C(details)
        self.client.bundle_ids = set(bundle_ids or ())
        self.client.last_gen_drops = list(last_gen_drops or [])
        self.client.last_gen_bundles = list(last_gen_bundles or [])
        self.ctx = {"client": self.client,
                    "cfg": {"finders": {"combo": combo or {}, "upgrade": upgrade or {}},
                            "drop_detection": dd}}

    class _C:
        def __init__(self, details):
            self._details = details

        def get_rolimons_fetch_error(self):
            return None

        def fetch_rolimons_item_details(self):
            return self._details


_BUNDLE_DETAILS = {"101": _row("Alpha", "ALP", 100, 250, demand=3),
                   "103": _row("Gamma", "GAM", 50, 100, demand=1),
                   "555": _row("Some Face Pack", "SFP", 300, -1)}


class TestBundleIdentity(unittest.TestCase):
    def test_pool_marks_bundles_via_bundle_ids(self):
        from finders.upgrade_finder import build_rolimons_pool
        flat = build_rolimons_pool(_BUNDLE_DETAILS, exclude_bundles=True,
                                   bundle_ids={"555"})
        self.assertTrue(flat[555]["is_bundle"])
        self.assertFalse(flat[101]["is_bundle"])
        # no ids passed -> old behavior (everything looks like an asset)
        blind = build_rolimons_pool(_BUNDLE_DETAILS, exclude_bundles=True)
        self.assertFalse(blind[555]["is_bundle"])

    def test_valued_bundle_flag_reaches_finder(self):
        # Regression: route's items list once dropped is_bundle, so VALUED
        # bundles (e.g. Miss Scarlet, value 20000) sailed into combos with
        # exclude_bundles on. Only unvalued bundles were ever caught by the
        # is_valued gate - the old fixture hid exactly this leak.
        details = {"101": _row("Alpha", "ALP", 100, 250, demand=3),
                   "777": _row("Miss Scarlet", "MSS", 300, 20000, demand=2)}
        ctx = _AttrsCtx(details, combo={"exclude_bundles": True},
                        bundle_ids={"777"})
        called = {}
        try:
            srv._ctx.clear()
            app = srv.create_app().test_client()
            def spy(items, *a, **k):
                called["items"] = items
                return []
            with mock.patch.object(srv, "_build_context", return_value=ctx.ctx), \
                 mock.patch.object(srv.combo_finder, "generate_combos", side_effect=spy):
                r = app.post("/api/combo/generate",
                             json={"anchor_asset_id": 101, "targets": {}})
            self.assertEqual(r.status_code, 200)
            flags = {i["id"]: i["is_bundle"] for i in called["items"]}
            self.assertEqual(set(flags), {777})      # anchor popped, bundle tagged
            self.assertTrue(flags[777])
        finally:
            srv._ctx.clear()


    def test_combo_route_excludes_and_stashes_bundles(self):
        srv._ctx.clear()
        app = srv.create_app().test_client()
        ctx = _AttrsCtx(_BUNDLE_DETAILS, combo={"exclude_bundles": True},
                        bundle_ids={"555"})
        called = {}

        def spy(items, *a, **k):
            called["ids"] = [i["id"] for i in items]
            return []

        try:
            with mock.patch.object(srv, "_build_context", return_value=ctx.ctx), \
                 mock.patch.object(srv.combo_finder, "generate_combos", side_effect=spy):
                r = app.post("/api/combo/generate",
                             json={"anchor_asset_id": 103, "targets": {}})
            self.assertEqual(r.status_code, 200)
            self.assertNotIn(555, called["ids"])          # bundle filtered out
            self.assertEqual(ctx.client.last_gen_bundles, ["Some Face Pack"])
        finally:
            srv._ctx.clear()


class TestExportRoute(unittest.TestCase):
    def setUp(self):
        provider = mock.Mock()
        provider.catalog.return_value = {"items": {}, "fetched_at": 0,
                                         "stale": False, "revision": 0}
        patch = mock.patch.object(srv, "_routility_service", return_value=provider)
        patch.start()
        self.addCleanup(patch.stop)
        from core import state
        srv._ctx.clear()
        state.session_hard_ccids.add("ccid-h")
        state.session_upgrade_ccids.add("ccid-u")
        srv._last_gate_instances.clear()
        srv._last_gate_instances.extend([
            {"ccid": "ccid-h", "name": "Gold Clockwork Headphones",
             "serial_number": 259022},
            {"ccid": "ccid-x", "name": "Unrelated Copy", "serial_number": 1},
        ])
        self.state = state
        self.app = srv.create_app().test_client()

    def tearDown(self):
        from core import state
        state.session_hard_ccids.clear()
        state.session_upgrade_ccids.clear()
        srv._last_gate_instances.clear()
        srv._ctx.clear()

    def test_export_sections_names_and_resolution(self):
        ctx = _AttrsCtx(
            {"556": _row("FacePack B", "FPB", 10, -1)},
            combo={"blacklisted_ids": [777], "max_item_value": 60000},
            upgrade={"blacklisted_ccids": ["legacy-ccid"],
                     "include_on_hold": True},
            dd={"enabled": True, "drop_whitelist": [888]},
            last_gen_drops=["Dropped Item A"], last_gen_bundles=["Face B"])
        ctx.ctx["cfg"]["routility_drop_detection"] = {"drop_whitelist": ["556"]}
        with mock.patch.object(srv, "_build_context", return_value=ctx.ctx):
            r = self.app.get("/api/export/drops")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/plain", r.content_type)
        body = r.get_data(as_text=True)
        self.assertIn("=== Hard-excluded copies (this session) ===", body)
        self.assertIn("Gold Clockwork Headphones - serial 259022", body)
        self.assertIn("=== Upgrade-excluded items (this session) ===", body)
        self.assertIn("ccid-u - ccid-u", body)         # not in gate cache -> raw fallback
        self.assertIn("Drop-detection drops", body)
        self.assertIn("Dropped Item A", body)
        rol, rt = body.split("=== RoUtility drop detection ===")
        self.assertIn("=== Rolimons drop detection ===", rol)
        self.assertIn("Excluded from drop checks: 888 (888)", rol)
        self.assertIn("Excluded from drop checks: FacePack B (556)", rt)
        self.assertIn("Bundles excluded by filter", body)
        self.assertIn("Face B", body)
        self.assertIn("(blank = any)", body)           # whitelisted ids empty
        self.assertIn("legacy-ccid", body)             # unknown ccid falls back to raw id
        self.assertIn("Exclude bundles: On", body)


class TestGenerationMetadataApi(unittest.TestCase):
    """BF-13: per-request generation metadata in combo/upgrade responses."""

    def setUp(self):
        srv._ctx.clear()
        self.app = srv.create_app().test_client()
        self._orig_skip = srv.drop_detection.last_skip_reason
        srv.drop_detection.last_skip_reason = None

    def tearDown(self):
        srv.drop_detection.last_skip_reason = self._orig_skip
        srv._ctx.clear()

    class _Client:
        def __init__(self, details, ts=None):
            self._details = details
            if ts is not None:
                self._details_cache = (ts, details)

        def get_rolimons_fetch_error(self):
            return None

        def fetch_rolimons_item_details(self):
            return self._details

    def _ctx(self, details, combo=None, dd=None, ts=None):
        return {"client": self._Client(details, ts=ts),
                "cfg": {"finders": {"upgrade": {}, "combo": combo or {}},
                        "drop_detection": dd}}

    @staticmethod
    def _post_combo(app):
        return app.post("/api/combo/generate",
                        json={"anchor_asset_id": "102", "targets": {"2": "350"}})

    def test_combo_uses_builtin_tiers_on_first_run(self):
        dd = {"enabled": True, "price_ranges": {"0-100000": 200}}
        details = {**_DETAILS, "101": _row("Alpha", "ALP", 39000, 42000, demand=3)}
        ctx = self._ctx(details, dd=dd)
        with tempfile.TemporaryDirectory() as data, \
             mock.patch.object(srv.drop_detection, "data_dir", return_value=data), \
             mock.patch.object(srv.drop_detection, "fetch_best_prices", return_value={101: 39000}), \
             mock.patch.object(srv, "_build_context", return_value=ctx):
            body = self._post_combo(self.app).get_json()
            self.assertFalse(os.path.exists(os.path.join(data, "Values.txt")))
        self.assertEqual(body["generation"]["drop_detection"]["state"], "applied")
        self.assertEqual(body["generation"]["drop_detection"]["checked_count"], 1)

    def test_combo_disabled_metadata_and_stale_global_ignored(self):
        srv.drop_detection.last_skip_reason = "best-price fetch failed"
        ctx = self._ctx(_DETAILS, ts=111.0)
        with mock.patch.object(srv, "_build_context", return_value=ctx):
            r = self._post_combo(self.app)
        body = r.get_json()
        gen = body["generation"]
        self.assertEqual(gen["drop_detection"]["state"], "disabled")
        self.assertIsNone(gen["drop_detection"]["reason"])
        self.assertIsNone(body["drop_detection_error"])
        self.assertEqual(gen["itemdetails_fetched_at"], 111.0)
        self.assertTrue(body["results"])
        self.assertTrue(all(x["generation"] == gen for x in body["results"]))

    def test_combo_zero_results_still_carry_metadata(self):
        ctx = self._ctx(_DETAILS)
        with mock.patch.object(srv, "_build_context", return_value=ctx):
            r = self.app.post("/api/combo/generate",
                              json={"anchor_asset_id": "102",
                                    "targets": {"2": "999999"}})
        body = r.get_json()
        self.assertEqual(body["results"], [])
        self.assertEqual(body["generation"]["drop_detection"]["state"], "disabled")
        self.assertIn("itemdetails_fetched_at", body["generation"])

    def test_combo_failed_status_surfaces_reason_not_global(self):
        def fake(items, dd_config, already_blacklisted, status=None):
            status.update({"state": "failed",
                           "reason": "could not load value tiers (x)",
                           "best_prices_fetched_at": None, "eligible_count": 0,
                           "checked_count": 0, "missing_best_price_count": 0})
            srv.drop_detection.last_skip_reason = "a DIFFERENT stale error"
            return items
        ctx = self._ctx(_DETAILS, dd={"enabled": True})
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
             mock.patch.object(srv.drop_detection, "apply_drop_detection",
                               side_effect=fake):
            r = self._post_combo(self.app)
        body = r.get_json()
        self.assertEqual(body["generation"]["drop_detection"]["state"], "failed")
        self.assertIn("value tiers", body["drop_detection_error"])
        self.assertNotIn("DIFFERENT", body["drop_detection_error"])

    def test_combo_applied_status_null_error_despite_global(self):
        def fake(items, dd_config, already_blacklisted, status=None):
            status.update({"state": "applied", "reason": None,
                           "best_prices_fetched_at": 42.0, "eligible_count": 2,
                           "checked_count": 2, "missing_best_price_count": 0})
            srv.drop_detection.last_skip_reason = "best-price fetch failed"
            return items
        ctx = self._ctx(_DETAILS, dd={"enabled": True})
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
             mock.patch.object(srv.drop_detection, "apply_drop_detection",
                               side_effect=fake):
            r = self._post_combo(self.app)
        body = r.get_json()
        self.assertEqual(body["generation"]["drop_detection"]["state"], "applied")
        self.assertIsNone(body["drop_detection_error"])

    def test_combo_sequential_generations_independent(self):
        statuses = []
        real = srv.drop_detection.apply_drop_detection

        def spy(items, dd_config, already_blacklisted, status=None):
            statuses.append(status)
            return real(items, dd_config, already_blacklisted, status=status)

        ctx = self._ctx(_DETAILS)
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
             mock.patch.object(srv.drop_detection, "apply_drop_detection",
                               side_effect=spy):
            r1 = self._post_combo(self.app)
            r2 = self._post_combo(self.app)
        self.assertEqual(len(statuses), 2)
        self.assertIsNot(statuses[0], statuses[1])
        g1 = r1.get_json()["generation"]
        g2 = r2.get_json()["generation"]
        self.assertEqual(g1["drop_detection"]["state"], "disabled")
        self.assertEqual(g2["drop_detection"]["state"], "disabled")

    def test_upgrade_response_generation_from_finder(self):
        def fake(client, ucfg, uid, excluded_ccids=None, verbose=False,
                 value_overrides=None, generation=None):
            generation["itemdetails_fetched_at"] = 55.0
            generation["drop_detection"] = {
                "state": "disabled", "reason": None,
                "best_prices_fetched_at": None, "eligible_count": 0,
                "checked_count": 0, "missing_best_price_count": 0}
            return [{"group_name": "UpT1", "generation": generation}]

        srv.drop_detection.last_skip_reason = "best-price fetch failed"
        ctx = self._ctx({})
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
             mock.patch.object(srv.upgrade_finder, "generate_upgrades",
                               side_effect=fake):
            r = self.app.post("/api/upgrade/generate", json={"user_id": 7})
        body = r.get_json()
        self.assertEqual(body["generation"]["itemdetails_fetched_at"], 55.0)
        self.assertEqual(body["generation"]["drop_detection"]["state"], "disabled")
        self.assertIsNone(body["drop_detection_error"])
        self.assertEqual(body["results"][0]["generation"], body["generation"])

    def test_upgrade_zero_results_still_return_generation(self):
        def fake(client, ucfg, uid, excluded_ccids=None, verbose=False,
                 value_overrides=None, generation=None):
            generation["itemdetails_fetched_at"] = None
            generation["drop_detection"] = {
                "state": "failed",
                "reason": "itemdetails unavailable; drop detection not run",
                "best_prices_fetched_at": None, "eligible_count": 0,
                "checked_count": 0, "missing_best_price_count": 0}
            return []

        ctx = self._ctx({})
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
             mock.patch.object(srv.upgrade_finder, "generate_upgrades",
                               side_effect=fake):
            r = self.app.post("/api/upgrade/generate", json={"user_id": 7})
        body = r.get_json()
        self.assertEqual(body["results"], [])
        self.assertIn("itemdetails unavailable", body["drop_detection_error"])
        self.assertEqual(body["generation"]["drop_detection"]["state"], "failed")

    def test_upgrade_error_derived_from_this_generation_not_global(self):
        def fake(client, ucfg, uid, excluded_ccids=None, verbose=False,
                 value_overrides=None, generation=None):
            generation["drop_detection"] = {
                "state": "applied", "reason": None,
                "best_prices_fetched_at": 9.0, "eligible_count": 3,
                "checked_count": 3, "missing_best_price_count": 0}
            srv.drop_detection.last_skip_reason = "boom"
            return []

        ctx = self._ctx({})
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
             mock.patch.object(srv.upgrade_finder, "generate_upgrades",
                               side_effect=fake):
            r = self.app.post("/api/upgrade/generate", json={"user_id": 7})
        self.assertIsNone(r.get_json()["drop_detection_error"])


class TestGenerationSummaryJs(unittest.TestCase):
    """BF-13 UI helpers in index.html, exercised under node if installed."""

    @staticmethod
    def _extract_fn(src, name):
        i = src.index(f"function {name}(")
        j = src.index("{", i)
        depth = 0
        for k in range(j, len(src)):
            if src[k] == "{":
                depth += 1
            elif src[k] == "}":
                depth -= 1
                if depth == 0:
                    return src[i:k + 1]
        raise AssertionError(f"{name} not closed")

    def test_summary_and_warn_helpers(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node runtime not installed")
        src = open(os.path.join(os.path.dirname(__file__), "..",
                                "webui", "templates", "index.html"),
                   encoding="utf-8").read()
        fns = "\n".join(self._extract_fn(src, n)
                        for n in ("esc", "generationSummary", "maybeDropWarn"))
        harness = fns + r"""
globalThis.StableDOM ||= {render:(host,html)=>(host.innerHTML=html)};
const els = {};
const document = { getElementById: id =>
  els[id] || (els[id] = {textContent: "", classList: {add(){ this.open = true; }}}) };
const $ = id => document.getElementById(id);
function assert(cond, msg){ if(!cond){ console.error("FAIL: " + msg); process.exit(1); } }

maybeDropWarn({state: "disabled", reason: null});
assert(!$("ddWarnModal").classList.open, "disabled must not warn");
maybeDropWarn({state: "failed", reason: "best-price fetch failed"});
assert(els.ddWarnBody.textContent.indexOf("best-price fetch failed") >= 0,
       "failed reason shown");
els.ddWarnBody.textContent = "";
maybeDropWarn({state: "incomplete", reason: "2 of 5 eligible items missing best-price data"});
assert(els.ddWarnBody.textContent.indexOf("missing best-price data") >= 0,
       "second generation warns again");
assert(els.ddWarnBody.textContent.indexOf("is incomplete this generation") >= 0,
       "incomplete stated neutrally");
assert(els.ddWarnBody.textContent.indexOf("didn't run") < 0,
       "incomplete is not reported as 'didn't run'");
assert(els.ddWarnBody.textContent.indexOf("does not refresh session-cached prices") >= 0,
       "no implied refresh of cached prices");

const g = generationSummary({itemdetails_fetched_at: 1700000000,
  drop_detection: {state: "applied", reason: null,
                   best_prices_fetched_at: 1700000100,
                   eligible_count: 5, checked_count: 5,
                   missing_best_price_count: 0}});
assert(g.indexOf("applied") >= 0, "summary names state");
assert(g.indexOf("5") >= 0 && g.indexOf("checked") >= 0, "counts shown");
assert(!/1970|1969/.test(g), "unix seconds converted, not treated as ms");
assert(/snapshot/.test(g) && /not live|session/.test(g), "snapshot honesty");
const g2 = generationSummary({drop_detection: {state: "disabled"}});
assert(g2.indexOf("unavailable") >= 0, "absent details -> 'unavailable'");
assert(g2.indexOf("not used") >= 0, "disabled -> best price 'not used'");
const g3 = generationSummary({drop_detection: {
  state: "incomplete", reason: "no price_ranges in config",
  checked_count: 0, eligible_count: 0, missing_best_price_count: 0}});
assert(g3.indexOf("not used") >= 0, "pre-fetch incomplete -> 'not used'");
assert(generationSummary(null) === "", "null generation -> empty string");
const evil = generationSummary({drop_detection: {
  state: "failed", reason: "<img src=x onerror=alert(1)>",
  checked_count: 0, eligible_count: 0, missing_best_price_count: 0}});
assert(esc(evil).indexOf("<img") < 0, "reason escaped by esc()");
assert(esc(evil).indexOf("&lt;img") >= 0, "reason escaped by esc() (entity)");
console.log("JS-OK");
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                         encoding="utf-8") as f:
            f.write(harness)
            path = f.name
        try:
            r = subprocess.run([node, path], capture_output=True, text=True,
                               timeout=30)
        finally:
            os.unlink(path)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("JS-OK", r.stdout)

    def test_render_and_queue_wiring(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node runtime not installed")
        src = open(os.path.join(os.path.dirname(__file__), "..",
                                "webui", "templates", "index.html"),
                   encoding="utf-8").read()
        fns = "\n".join(self._extract_fn(src, n)
                         for n in ("esc", "fmt", "pctStr", "countNames", "generationSummary",
                                   "renderGenerationInfo", "reviewInventoryIndex", "reviewComparison", "sourceIcon", "itemBadgesFor",
                                   "reviewBadgeLine", "queueAll"))
        badges = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "webui",
                                              "static", "item-badges.js"))
        harness = "const ItemBadges=require(%r);\n" % badges + fns + r"""
globalThis.StableDOM ||= {render:(host,html)=>(host.innerHTML=html)};
const els = {};
const document = { getElementById: id =>
  els[id] || (els[id] = {innerHTML: "", textContent: ""}) };
const $ = id => document.getElementById(id);
const state = {results: [], queue: [], inv:[], itemBadgeMap:{}, queueRevision:0,
  pricing:{resultContributions:[],queueContributions:[]}};
let customCache={};
const PricingState = {visible:x=>x};
const BASIS_LABELS={rolimons_value:"Rolimons Value",routility_value:"RoUtility Value",routility_usd:"USD"};
let failQueue=false;
const ICONS = {x: "x"};
const pathBadge = () => "";
const emptyState = () => "";
const renderReview = () => renderGenerationInfo("review",state.results.map(trade=>trade.generation));
const show = () => {};
const refreshQueue = async () => true;
const fetch = async (url,opts) => failQueue?({ok:false,json:async()=>({error:'conflict'})}):
  ({ok:true,json:async()=>({revision:1,queue:state.pricing.resultContributions,contributions:state.pricing.resultContributions})});
const toast = () => {};
function assert(cond, msg){ if(!cond){ console.error("FAIL: " + msg); process.exit(1); } }

async function main(){
state.results = [
  {path: "downgrade", group_name: "D1",
   generation: {itemdetails_fetched_at: null,
     drop_detection: {state: "failed",
       reason: "<img src=x onerror=alert(1)>",
       checked_count: 0, eligible_count: 0, missing_best_price_count: 0}},
   detail: "Give: A (250) | Get: B (350)",
   review:{base_name:"A",item_names:["B"],anchor_value:250,total_value:350,
     give_rap:200,get_rap:300,overpay_pct:.4,avg_demand:2}},
  {path: "upgrade", group_name: "U1",
   generation: {itemdetails_fetched_at: 1700000000,
     drop_detection: {state: "applied", reason: null,
       best_prices_fetched_at: 1700000000,
       checked_count: 2, eligible_count: 2, missing_best_price_count: 0}},
   detail: "Give: C | Get: D",
   review:{give_names:["C"],get_name:"D",give_value:400,get_value:500,
     give_rap:300,get_rap:450,overpay_pct:.25,avg_demand:3}}
];
state.pricing.resultContributions=state.results;
renderReview();
const comparison = reviewComparison(state.results[0],new Map());
assert(comparison.value === "250 → 350",
       "financial comparison rendered in its column");
const warning=els.reviewGenerationWarning.textContent;
assert(warning.indexOf("<img") >= 0 &&
       els.reviewGenerationWarning.innerHTML === "",
       "hostile warning reason uses textContent, not HTML");
assert(!els.reviewGenerationBody,
       "no generation-details filler is rendered");
assert(state.results[0].generation && state.results[1].generation,
       "generation stays with each review result");
await queueAll();
assert(state.queue.length === 2 && state.results.length === 0,
       "all results queued");
assert(("generation" in state.queue[0]) && ("generation" in state.queue[1]),
        "generation metadata retained in queued contributions");
assert(state.queue[0].detail === "Give: A (250) | Get: B (350)",
       "queued detail keeps original financial text only");
assert(state.queue[0].detail.indexOf("snapshot") < 0,
        "display detail remains separate from generation metadata");
state.pricing.resultContributions=[{path:"custom",group_name:"pending",payload:{offer:{1:1},require:{2:1}}}];
state.results=state.pricing.resultContributions;
const priorQueue=state.queue.slice(); failQueue=true;
await queueAll();
assert(JSON.stringify(state.queue)===JSON.stringify(priorQueue),"failed queue POST keeps current queue");
assert(state.pricing.resultContributions[0].group_name==="pending",
        "failed queue POST keeps review contributions");
console.log("JS-OK");
}
main().catch(e=>{console.error(e);process.exit(1)});
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                         encoding="utf-8") as f:
            f.write(harness)
            path = f.name
        try:
            r = subprocess.run([node, path], capture_output=True, text=True,
                               timeout=30)
        finally:
            os.unlink(path)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("JS-OK", r.stdout)
