import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch
import requests
import threading

from core import config
from core import pricing, routility_http
from core.routility import RoutilityData


class RoutilityTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.seed = root / "seed.txt"
        self.override = root / "allowlist.json"
        self.session = Mock()
        self.now = [100.0]
        from core import routility_http, rate_limits
        routility_http._starts.clear()
        rate_limits._deadlines.pop(routility_http._SCOPE, None)
        self.addCleanup(routility_http._starts.clear)
        self.addCleanup(lambda: rate_limits._deadlines.pop(routility_http._SCOPE, None))
        self.transport_now = 0.0
        def advance(seconds):
            self.transport_now += seconds
        for name, fn in (("time.monotonic", lambda: self.transport_now),
                         ("time.sleep", advance)):
            p = patch(name, fn)
            p.start()
            self.addCleanup(p.stop)

    def service(self):
        return RoutilityData(session=self.session, clock=lambda: self.now[0])


class PricingConfigDefaultsTests(unittest.TestCase):
    def test_pricing_and_routility_drop_defaults_are_independent(self):
        defaults = config._upgrade_loaded({})
        self.assertEqual(defaults["pricing"]["display_value_basis"], "rolimons_value")
        self.assertTrue(defaults["pricing"]["robux_conversion"]["enabled"])
        self.assertEqual(defaults["pricing"]["robux_conversion"]["usd_per_1000"], "3")
        self.assertFalse(defaults["routility_drop_detection"]["enabled"])
        before = json.loads(json.dumps(defaults["drop_detection"]))
        defaults["routility_drop_detection"]["enabled"] = True
        self.assertEqual(defaults["drop_detection"], before)


class RoutilityCatalogTests(RoutilityTestCase):
    def test_stop_cancels_wait_for_another_catalog_refresh(self):
        service=self.service()
        stop=threading.Event()
        entered=threading.Event()
        finished=threading.Event()
        results=[]
        def worker():
            entered.set()
            try:
                service.catalog(stop_check=stop.is_set)
                results.append("returned")
            except RuntimeError:
                results.append("stopped")
            finally:
                finished.set()
        service._cache_lock.acquire()
        thread=threading.Thread(target=worker)
        thread.start()
        try:
            self.assertTrue(entered.wait(1))
            stop.set()
            self.assertTrue(finished.wait(.5),"Stop is blocked behind another refresh")
        finally:
            service._cache_lock.release()
            thread.join(2)
        self.assertEqual(results,["stopped"])
        self.session.get.assert_not_called()

    def response(self, body, status=200, url="https://routility.io/api/public/items"):
        response = Mock()
        response.status_code = status
        response.url = url
        response.headers = {}
        response.json.return_value = json.loads(body, parse_float=Decimal)
        response.text = body
        return response

    def test_bulk_catalog_preserves_wire_decimal_and_reuses_fresh_cache(self):
        self.session.get.return_value = self.response(
            '{"items":[{"id":"13793909","name":"Neon Calaca",'
            '"acr":"NC","value":2500,"usd":7.8}],"count":1}')
        data = self.service()
        first = data.catalog(for_generation=True)
        second = data.catalog(for_generation=True)
        self.assertEqual(first["items"]["13793909"]["usd"], Decimal("7.8"))
        self.assertEqual(first["revision"], second["revision"])
        self.assertEqual(self.session.get.call_count, 1)

    def test_bundle_quotes_use_explicit_bundle_id_not_legacy_face_id(self):
        self.session.get.return_value = self.response(json.dumps({"items": [
            {"id": "440739518", "bundleId": "6386515563933", "name": "Blue Galaxy Gaze",
             "value": 60000, "rap": 72954, "usd": 200, "priceBasis": "usd"},
            {"id": "162200666", "bundleId": "504989506044", "name": "Orange Starface",
             "value": 0, "rap": 2848, "usd": 6.84, "priceBasis": "rap"},
        ]}))
        catalog = self.service().catalog(for_generation=True)
        self.assertEqual(set(catalog["items"]), {"6386515563933", "504989506044"})
        self.assertEqual(catalog["items"]["6386515563933"]["source_id"], "440739518")
        self.assertEqual(catalog["items"]["6386515563933"]["bundleId"], "6386515563933")
        points = pricing.make_snapshot("routility_value", {}, catalog, {}, now=1)
        self.assertEqual(points["prices"], {"6386515563933": Decimal("60000"),
                                          "504989506044": Decimal("2848")})
        usd = pricing.make_snapshot("routility_usd", {}, catalog, {}, now=1)
        self.assertEqual(usd["prices"], {"6386515563933": Decimal("200")})

    def test_invalid_bundle_ids_are_not_reinterpreted_as_asset_quotes(self):
        for bundle_id in (True, 1.5, "0", "-1", "wrong", ""):
            with self.subTest(bundle_id=bundle_id):
                self.session.get.return_value = self.response(json.dumps({"items": [
                    {"id": "123", "bundleId": bundle_id, "value": 100}]}))
                self.assertEqual(self.service().catalog()["items"], {})

    def test_conflicting_asset_and_bundle_quotes_are_not_silently_merged(self):
        self.session.get.return_value = self.response(json.dumps({"items": [
            {"id": "100", "bundleId": "200", "value": 10},
            {"id": "200", "value": 20},
        ]}))
        with self.assertRaisesRegex(RuntimeError, "identity collision"):
            self.service().catalog(for_generation=True)

    def test_legacy_allowlist_artifacts_are_never_read_or_modified(self):
        seed_bytes = b"legacy-seed\n"
        override_bytes = b"{broken legacy state"
        self.seed.write_bytes(seed_bytes)
        self.override.write_bytes(override_bytes)
        self.session.get.return_value = self.response('{"items":[]}')
        self.service().catalog(for_generation=True)
        self.assertEqual(self.seed.read_bytes(), seed_bytes)
        self.assertEqual(self.override.read_bytes(), override_bytes)
        self.session.get.assert_called_once_with(
            "https://routility.io/api/public/items", timeout=(5, 20),
            allow_redirects=False, params=None,
            headers={"User-Agent": routility_http.USER_AGENT, "Cookie": "", "Authorization": None},
            auth=())

    def test_catalog_snapshots_do_not_expose_mutable_cache(self):
        self.session.get.return_value = self.response(
            '{"items":[{"id":"1","name":"A","value":5,"usd":1.2,"projected":true}]}')
        data = self.service()
        first = data.catalog(for_generation=True)
        first["items"]["1"]["name"] = "changed"
        first["items"]["1"]["projected"] = False
        fresh = data.catalog(for_generation=True)["items"]["1"]
        self.assertEqual(fresh["name"], "A")
        self.assertTrue(fresh["projected"])

    def test_catalog_refresh_failure_only_serves_display_stale_within_window(self):
        self.session.get.return_value = self.response(
            '{"items":[{"id":"1","name":"A","priceBasis":"usd","usd":1,"projected":true}]}')
        data = self.service()
        first = data.catalog(for_generation=True)
        self.assertEqual(first["revision"], 1)
        self.now[0] = 161
        self.session.get.side_effect = requests.ConnectionError("offline")
        stale = data.catalog()
        self.assertTrue(stale["stale"])
        self.assertTrue(stale["items"]["1"]["projected"])
        with self.assertRaisesRegex(RuntimeError, "catalog unavailable"):
            data.catalog(for_generation=True)
        self.assertEqual(self.session.get.call_count, 7)
        self.assertTrue(all(call.args[0] == "https://routility.io/api/public/items"
                            for call in self.session.get.call_args_list))
        self.now[0] = 401
        with self.assertRaisesRegex(RuntimeError, "catalog unavailable"):
            data.catalog()

    def test_catalog_preserves_bulk_classification_and_strict_flags(self):
        self.session.get.return_value = self.response(
            '{"items":['
            '{"id":"1","priceBasis":"usd","usd":7.8,"projected":true,'
            '"hyped":false,"hoarded":true,"rare":true,"ultra":false},'
            '{"id":"2","priceBasis":"rap","usd":9,"projected":"false",'
            '"hyped":1,"hoarded":{},"rare":null,"ultra":false},'
            '{"id":"3","priceBasis":"USD","usd":2,"projected":false}]}')
        items = self.service().catalog(for_generation=True)["items"]
        self.assertEqual(items["1"]["priceBasis"], "usd")
        self.assertEqual(items["1"]["usd"], Decimal("7.8"))
        self.assertEqual([items["1"][k] for k in ("projected", "hyped", "hoarded", "rare", "ultra")],
                         [True, False, True, True, False])
        self.assertIsNone(items["2"]["projected"])
        self.assertIsNone(items["2"]["hyped"])
        self.assertIsNone(items["2"]["hoarded"])
        self.assertIsNone(items["2"]["rare"])
        self.assertIsNone(items["3"]["priceBasis"])
