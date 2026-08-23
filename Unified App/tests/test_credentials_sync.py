"""Credential-sync endpoint semantics (merge-only-non-empty, secrets untouchable)."""
import copy
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from core import config as core_config
from webui import server as srv


def _base_cfg():
    return {
        "credentials": {"roblox_cookie": "OLD", "opt_secret": "SECRET-TOTP",
                        "roblox_cloud_api_key": "SECRET-KEY"},
        "rolimons": {"roli_data": "OLD-RD", "roli_verification": "OLD-RV"},
        "app": {"user_id": 1},
    }


class TestCredentialsSync(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._patcher = mock.patch.object(core_config, "data_dir", lambda: self._tmp)
        self._patcher.start()
        self._ctx_bak = dict(srv._ctx)
        self.cfg = _base_cfg()
        srv._ctx.clear()
        srv._ctx.update({"cfg": self.cfg, "client": None,
                         "bot": type("StubBot", (), {"status": lambda s: {"running": False}})(),
                         "log": [], "sig": srv._cred_sig(self.cfg), "_warned_swap": False})
        self.client = srv.create_app().test_client()

    def tearDown(self):
        self._patcher.stop()
        srv._ctx.clear()
        srv._ctx.update(self._ctx_bak)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_ping_ok(self):
        r = self.client.get("/api/ping")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json(), {"ok": True})

    def test_empty_values_ignored(self):
        r = self.client.post("/api/credentials-sync", json={
            "roblox_cookie": "", "user_id": "", "roli_data": "  ",
            "roli_verification": ""})
        body = r.get_json()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(body["updated"], [])
        self.assertEqual(self.cfg["credentials"]["roblox_cookie"], "OLD")

    def test_valid_update_applied_and_persisted(self):
        r = self.client.post("/api/credentials-sync", json={
            "roblox_cookie": "NEW-COOKIE", "user_id": 42,
            "roli_data": "NEW-RD", "roli_verification": "NEW-RV"})
        body = r.get_json()
        self.assertEqual(body["ok"], True)
        self.assertEqual(sorted(body["updated"]),
                         sorted(["roblox_cookie", "user_id", "roli_data", "roli_verification"]))
        on_disk = json.load(open(os.path.join(self._tmp, "config.json")))
        self.assertEqual(on_disk["credentials"]["roblox_cookie"], "NEW-COOKIE")
        self.assertEqual(on_disk["app"]["user_id"], 42)

    def test_manual_secrets_never_touched(self):
        before = copy.deepcopy(self.cfg["credentials"])
        self.client.post("/api/credentials-sync", json={
            "roblox_cookie": "NEW", "user_id": 7,
            "roli_data": "RD", "roli_verification": "RV",
            "opt_secret": "HACK-ATTEMPT", "roblox_cloud_api_key": "HACK"})
        self.assertEqual(self.cfg["credentials"]["opt_secret"], before["opt_secret"])
        self.assertEqual(self.cfg["credentials"]["roblox_cloud_api_key"],
                         before["roblox_cloud_api_key"])

    def test_bad_body_400(self):
        r = self.client.post("/api/credentials-sync", data="not json",
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/credentials-sync", json=[1, 2])
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
