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


if __name__ == "__main__":
    unittest.main()
