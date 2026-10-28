"""wizard-slim backend: combo market-pool (valued items only) + upgrade overrides."""
import os
import shutil
import subprocess
import tempfile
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
def _row(name, acr, rap, val, demand=-1):
    return [name, acr, rap, val, -1, demand, -1, -1]

# REAL fetch_rolimons_item_details output is the FLAT merged dict
# {asset_id_str: [name, acr, rap, value, ?, demand, trend, projected]} —
# not an {'assets':..,'bundles':..} wrapper. Regression guard for the
# empty-pool bug this fixture shape once hid.
_DETAILS = {"101": _row("Alpha", "ALP", 100, 250, demand=3),
            "102": _row("Beta", "BET", 90, -1),    # unvalued: rap-only -> excluded
            "103": _row("Gamma", "GAM", 50, 100, demand=1)}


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

    def test_overrides_threaded_to_finder(self):
        captured = {}
        def fake_generate(client, ucfg, uid, excluded_ccids=None, verbose=False,
                          value_overrides=None, generation=None):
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

class TestSendStartBridge(unittest.TestCase):
    """P1: queue entries -> trade_groups store before bot.start."""

    def setUp(self):
        srv._ctx.clear()
        self.app = srv.create_app().test_client()
        self.saved = None
        self.started = {}

        started_ref = self.started

        class B:
            def status(self):
                return {"running": False}

            def start(self, max_trades_sent=None, dry_run=False):
                started_ref["args"] = (max_trades_sent, dry_run)

        self.bot = B()
        ctx = {"cfg": {}, "client": None, "bot": self.bot, "log": []}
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

    def tearDown(self):
        self._p3.stop(); self._p2.stop(); self._p1.stop(); srv._ctx.clear()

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
        self.app = srv.create_app().test_client()

    def tearDown(self):
        srv._ctx.clear()
        srv.state._queue.clear()

    def test_post_then_get_roundtrip_wrapped(self):
        entry = {"path": "downgrade", "group_name": "DownBET1", "detail": "x"}
        r = self.app.post("/api/queue", json={"queue": [entry]})
        self.assertEqual(r.status_code, 200)
        g = self.app.get("/api/queue")
        body = g.get_json()
        self.assertEqual(body, {"queue": [entry]})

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

    def tearDown(self):
        from core import state
        state.clear_session_exclusions()
        srv._ctx.clear()
        srv._last_gate_instances.clear()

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
                        for n in ("esc", "generationSummary", "renderReview",
                                  "queueAll"))
        harness = fns + r"""
const els = {};
const document = { getElementById: id =>
  els[id] || (els[id] = {innerHTML: "", textContent: ""}) };
const $ = id => document.getElementById(id);
const state = {results: [], queue: []};
const ICONS = {x: "x"};
const pathBadge = () => "";
const emptyState = () => "";
const filterReview = () => {};
const show = () => {};
const saveQueue = async () => true;
function assert(cond, msg){ if(!cond){ console.error("FAIL: " + msg); process.exit(1); } }

state.results = [
  {path: "downgrade", group_name: "D1",
   generation: {itemdetails_fetched_at: null,
     drop_detection: {state: "failed",
       reason: "<img src=x onerror=alert(1)>",
       checked_count: 0, eligible_count: 0, missing_best_price_count: 0}},
   detail: "Give: A (250) | Get: B (350)"},
  {path: "upgrade", group_name: "U1",
   generation: {itemdetails_fetched_at: 1700000000,
     drop_detection: {state: "applied", reason: null,
       best_prices_fetched_at: 1700000000,
       checked_count: 2, eligible_count: 2, missing_best_price_count: 0}},
   detail: "Give: C | Get: D"}
];
renderReview();
const html = els.reviewList.innerHTML;
assert(html.indexOf("Give: A (250) | Get: B (350)") >= 0,
       "financial detail rendered");
assert(html.indexOf("&lt;img") >= 0 && html.indexOf("<img") < 0,
       "hostile reason escaped by esc");
assert(html.indexOf("snapshot") >= 0, "generation summary rendered at review");
assert(state.results[0].generation && state.results[1].generation,
       "generation stays with each review result");
queueAll();
assert(state.queue.length === 2 && state.results.length === 0,
       "all results queued");
assert(!("generation" in state.queue[0]) && !("generation" in state.queue[1]),
       "generation stripped before queue serialization");
assert(state.queue[0].detail === "Give: A (250) | Get: B (350)",
       "queued detail keeps original financial text only");
assert(state.queue[0].detail.indexOf("snapshot") < 0,
       "no provenance text in queued detail");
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
