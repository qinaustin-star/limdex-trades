"""_build_context credential-refresh semantics + gate route error propagation."""
import shutil
import tempfile
import unittest
from unittest import mock

from core import config as core_config
from webui import server as srv


def _cfg(cookie="COOKIE-A"):
    return {
        "credentials": {"roblox_cookie": cookie, "opt_secret": "TOTP",
                        "roblox_cloud_api_key": "KEY"},
        "rolimons": {"roli_data": "RD", "roli_verification": "RV"},
        "app": {"user_id": 1},
    }


class _FakeBot:
    def __init__(self, client=None, cfg=None, log_fn=None):
        self.client = client
        self.log_fn = log_fn
        self._running = False

    def status(self):
        return {"running": self._running}


class _FakeClient:
    def __init__(self, **kw):
        self.kw = kw


@mock.patch("core.roblox_api.RobloxClient", _FakeClient)
@mock.patch.object(srv, "TradeBotService", _FakeBot)
class TestBuildContextRefresh(unittest.TestCase):
    def setUp(self):
        srv._ctx.clear()
        self._p = mock.patch.object(core_config, "ensure_ready", lambda: _cfg())
        self._p.start()

    def tearDown(self):
        self._p.stop()
        self._p.stop()
        srv._ctx.clear()

    def test_builds_once_and_reuses_same_client(self):
        c1 = srv._build_context()["client"]
        c2 = srv._build_context()["client"]
        self.assertIs(c1, c2)

    def test_idle_rebuilds_when_cookie_changes_on_disk(self):
        c1 = srv._build_context()["client"]
        with mock.patch.object(core_config, "ensure_ready",
                               lambda: _cfg("COOKIE-B")):
            c2 = srv._build_context()["client"]
        self.assertIsNot(c1, c2)
        self.assertEqual(srv._ctx["sig"][0], "COOKIE-B")

    def test_running_send_keeps_client_then_swaps_when_idle(self):
        c1 = srv._build_context()["client"]
        srv._ctx["bot"]._running = True
        with mock.patch.object(core_config, "ensure_ready",
                               lambda: _cfg("COOKIE-B")):
            kept = srv._build_context()["client"]
            self.assertIs(c1, kept)
            self.assertTrue(any("send is running" in m for m in srv._ctx["log"]))
            srv._ctx["bot"]._running = False
            swapped = srv._build_context()["client"]
        self.assertIsNot(c1, swapped)

    def test_force_rebuild_while_running_keeps_client(self):
        # save_config passes force=True on credential change; it must NOT
        # orphan the live bot thread (status/log would follow a fresh idle
        # bot: unstoppable, and Start would launch a second concurrent send).
        c1 = srv._build_context()["client"]
        srv._ctx["bot"]._running = True
        with mock.patch.object(core_config, "ensure_ready",
                               lambda: _cfg("COOKIE-B")):
            kept = srv._build_context(force=True)["client"]
        self.assertIs(c1, kept)
        self.assertTrue(any("send is running" in m for m in srv._ctx["log"]))
        srv._ctx["bot"]._running = False


class TestGateRouteErrors(unittest.TestCase):
    def setUp(self):
        srv._ctx.clear()
        self._tmp = tempfile.mkdtemp()
        self._p = mock.patch.object(core_config, "data_dir", lambda: self._tmp)
        self._p.start()
        self._p2 = mock.patch.object(core_config, "ensure_ready", lambda: _cfg())
        self._p2.start()
        self.app = srv.create_app().test_client()

    def tearDown(self):
        self._p2.stop()
        self._p.stop()
        srv._ctx.clear()
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_gate_returns_502_json_with_real_reason(self):
        class Boom:
            def fetch_rolimons_item_details(self):
                return {}

            def iter_tradable_items(self, uid):
                raise RuntimeError("tradableItems HTTP 401 - cookie invalid")

        srv._ctx.update({"client": Boom(), "cfg": _cfg(),
                         "bot": _FakeBot(), "log": [],
                         "sig": srv._cred_sig(_cfg()), "_warned_swap": False})
        r = self.app.get("/api/gate?user_id=1")
        self.assertEqual(r.status_code, 502)
        self.assertIn("401", r.get_json()["error"])

    def test_gate_client_build_failure_is_json_not_html(self):
        with mock.patch.object(srv, "_build_context",
                               side_effect=RuntimeError("csrf boom")):
            r = self.app.get("/api/gate?user_id=1")
        self.assertEqual(r.status_code, 502)
        self.assertIn("csrf boom", r.get_json()["error"])


class TestPhase34Routes(unittest.TestCase):
    def setUp(self):
        srv._ctx.clear()
        self._tmp = tempfile.mkdtemp()
        self._p = mock.patch.object(core_config, "data_dir", lambda: self._tmp)
        self._p.start()
        self._p2 = mock.patch.object(core_config, "ensure_ready", lambda: _cfg())
        self._p2.start()
        self.app = srv.create_app().test_client()

    def tearDown(self):
        self._p2.stop()
        self._p.stop()
        srv._ctx.clear()
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_groups_routes_are_gone(self):
        # GET+POST /api/groups were never fetched by the UI, and POST was
        # the one state writer with no send-running check.
        self.assertEqual(self.app.get("/api/groups").status_code, 404)
        self.assertEqual(
            self.app.post("/api/groups", json={"groups": []}).status_code, 404)

    def test_log_n0_returns_empty_not_everything(self):
        srv._ctx.update({"client": None, "cfg": _cfg(), "bot": _FakeBot(),
                         "log": ["a", "b"],
                         "sig": srv._cred_sig(_cfg()), "_warned_swap": False})
        body = self.app.get("/api/log?n=0").get_json()
        self.assertEqual(body["lines"], [])
        self.assertEqual(body["total"], 2)

    def test_rename_collision_refuses(self):
        for name in ("aaa", "bbb"):
            r = self.app.post("/api/saves",
                              json={"name": name, "data": {"assets": {"1": name}}})
            self.assertEqual(r.status_code, 200)
        r = self.app.post("/api/saves/rename", json={"from": "aaa", "to": "bbb"})
        self.assertEqual(r.status_code, 409)
        self.assertIn("already exists", r.get_json()["error"])
        # victim intact
        body = self.app.get("/api/saves/bbb").get_json()
        self.assertEqual(body, {"assets": {"1": "bbb"}, "version": 1})

    def test_start_while_running_is_409(self):
        bot = _FakeBot()
        bot._running = True
        srv._ctx.update({"client": _FakeClient(), "cfg": _cfg(), "bot": bot,
                         "log": [], "sig": srv._cred_sig(_cfg()),
                         "_warned_swap": False})
        r = self.app.post("/api/send/start", json={})
        self.assertEqual(r.status_code, 409)

    def test_jobs_snapshot_has_no_chips(self):
        from executor.trade_bot import TradeBotService
        cfg = dict(_cfg())
        cfg.update({
            "trading_limits": {"only_one_trade_per_tradegroup": True},
            "delays": {"start_time_delay_minutes": 0,
                       "between_trade_types_seconds": 0,
                       "between_users_seconds": 0},
            "filters": {}, "discord": {},
        })
        bot = TradeBotService(_FakeClient(), cfg, log_fn=lambda m: None)
        self.assertNotIn("chips", bot.jobs_snapshot())


if __name__ == "__main__":
    unittest.main()
