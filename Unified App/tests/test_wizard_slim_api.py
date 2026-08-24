"""wizard-slim backend: combo market-pool (valued items only) + upgrade overrides."""
import unittest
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
def _row(name, acr, rap, val):
    return [name, acr, rap, val, -1, -1, -1, -1]

# REAL fetch_rolimons_item_details output is the FLAT merged dict
# {asset_id_str: [name, acr, rap, value, ?, demand, trend, projected]} —
# not an {'assets':..,'bundles':..} wrapper. Regression guard for the
# empty-pool bug this fixture shape once hid.
_DETAILS = {"101": _row("Alpha", "ALP", 100, 250),
            "102": _row("Beta", "BET", 90, -1),    # unvalued: rap-only -> excluded
            "103": _row("Gamma", "GAM", 50, 100)}


class TestComboMarketPool(unittest.TestCase):
    def setUp(self):
        srv._ctx.clear()
        self.app = srv.create_app().test_client()

    def tearDown(self):
        srv._ctx.clear()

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

    def test_no_valued_items_502(self):
        with mock.patch.object(srv, "_build_context",
                               return_value=_stub_ctx({})):
            r = self.app.post("/api/combo/generate", json={"anchor_asset_id": "101",
                                                           "targets": {}})
        self.assertEqual(r.status_code, 502)


class TestUpgradeOverrides(unittest.TestCase):
    def setUp(self):
        srv._ctx.clear()
        self.app = srv.create_app().test_client()

    def tearDown(self):
        srv._ctx.clear()

    def test_overrides_threaded_to_finder(self):
        captured = {}
        def fake_generate(client, ucfg, uid, excluded_ccids=None, verbose=False,
                          value_overrides=None):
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
