"""Request body cap on the local web service.

MAX_CONTENT_LENGTH is a defence-in-depth layer behind the host/origin checks.
This app only listens on loopback and rejects foreign hosts and cross-site
writes, so nothing legitimate should ever come close to the limit - the largest
real payload is a save or the trade-group file at a few tens of KB, and the
multi-megabyte owner caches are read from disk and never posted.
"""
import json
import os
import tempfile
import unittest
from unittest import mock

from core import state
from core import config as core_config
from webui import server as srv


class TestRequestCap(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        p = mock.patch.object(state, "data_dir", lambda: self._tmp.name)
        p.start()
        self.addCleanup(p.stop)
        self.app = srv.create_app().test_client()

    def test_cap_is_set(self):
        self.assertEqual(26 * 1024 * 1024,
                         srv.create_app().config["MAX_CONTENT_LENGTH"])

    def test_cap_is_generous_relative_to_real_payloads(self):
        """Guards against someone lowering it and breaking large saves."""
        cap = srv.create_app().config["MAX_CONTENT_LENGTH"]
        # a save holding 50k inventory items is well under 2 MB
        self.assertGreater(cap, 4 * 1024 * 1024)

    def test_oversized_post_is_rejected_not_accepted(self):
        r = self.app.post("/api/saves", data=b"x" * (27 * 1024 * 1024),
                          content_type="application/json")
        self.assertEqual(413, r.status_code)

    def test_ordinary_post_still_works(self):
        r = self.app.post("/api/saves", json={"name": "ok", "data": {}})
        self.assertEqual(200, r.status_code)
        saved = os.path.join(self._tmp.name, "saves", "ok.json")
        with open(saved, encoding="utf-8") as fh:
            self.assertEqual({"version": 1}, json.load(fh))

    def test_app_and_saves_path_never_build_config_or_client(self):
        with mock.patch.object(core_config, "ensure_ready",
                               side_effect=AssertionError("config load")) as ensure, \
             mock.patch.object(srv, "_build_context",
                               side_effect=AssertionError("client build")) as build, \
             mock.patch.object(srv.threading, "Thread") as th:
            app = srv.create_app().test_client()
            r = app.post("/api/saves", json={"name": "ok2", "data": {}})
            if th.call_args:
                th.call_args.kwargs["target"]()
        self.assertEqual(200, r.status_code)
        ensure.assert_not_called()
        build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
