import os
import json
import re
from copy import deepcopy
import unittest
from unittest import mock

from core import config as core_config
from webui import server as srv


class TestWarmContextOptIn(unittest.TestCase):
    def test_default_starts_no_thread_and_builds_nothing(self):
        with mock.patch.object(srv.threading, "Thread") as th, \
             mock.patch.object(core_config, "ensure_ready") as ensure, \
             mock.patch.object(srv, "_build_context") as build:
            srv.create_app()
        th.assert_not_called()
        ensure.assert_not_called()
        build.assert_not_called()

    def test_opt_in_constructs_daemon_thread_and_starts_it(self):
        fake_thread = mock.MagicMock()
        with mock.patch.object(srv.threading, "Thread",
                               return_value=fake_thread) as th, \
             mock.patch.object(srv, "_build_context") as build:
            srv.create_app(warm_context=True)
        th.assert_called_once()
        self.assertIs(th.call_args.kwargs.get("daemon"), True)
        fake_thread.start.assert_called_once_with()
        build.assert_not_called()

    def test_warm_target_fetches_item_details_once(self):
        fake_thread = mock.MagicMock()
        fake_client = mock.MagicMock()
        with mock.patch.object(srv.threading, "Thread",
                               return_value=fake_thread) as th, \
             mock.patch.object(srv, "_build_context",
                               return_value={"client": fake_client}) as build:
            srv.create_app(warm_context=True)
            th.call_args.kwargs["target"]()
        build.assert_called_once_with()
        fake_client.fetch_rolimons_item_details.assert_called_once_with()

    def test_warm_target_swallows_builder_failure(self):
        fake_thread = mock.MagicMock()
        with mock.patch.object(srv.threading, "Thread",
                               return_value=fake_thread) as th, \
             mock.patch.object(srv, "_build_context",
                               side_effect=RuntimeError("no creds")):
            srv.create_app(warm_context=True)
            th.call_args.kwargs["target"]()


class TestHomePageRendering(unittest.TestCase):
    def test_homepage_renders_real_template_without_network(self):
        for theme in ("light", "dark"):
            cfg = deepcopy(core_config._DEFAULTS)
            cfg["app"].update(theme=theme, user_id="7")
            cfg["credentials"]["roblox_cookie"] = "fixture-private-cookie"
            with self.subTest(theme=theme), \
                 mock.patch.object(srv, "_build_context") as build, \
                 mock.patch.object(srv.threading, "Thread") as thread, \
                 mock.patch.object(core_config, "ensure_ready", return_value=cfg) as ensure:
                app = srv.create_app()
                app.testing = True
                response = app.test_client().get("/", base_url="http://localhost")
                self.assertEqual(response.status_code, 200)
                self.assertIn("text/html", response.content_type)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertIn(b"customModal", response.data)
                thread.assert_not_called()
                build.assert_not_called()
                ensure.assert_called_once_with()
                bootstrap = json.loads(re.search(
                    r'<script id="startupConfig"[^>]*>(.*?)</script>',
                    response.get_data(as_text=True), re.S).group(1))
                self.assertEqual(bootstrap["app"], {"theme": theme, "user_id": "7"})
                self.assertEqual(bootstrap["finders"], cfg["finders"])
                self.assertNotIn("credentials", bootstrap)
                self.assertNotIn(b"fixture-private-cookie", response.data)


class TestMainEntryOptIn(unittest.TestCase):
    def test_main_and_dunder_main_request_warmup(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "..", "main.py"),
                  encoding="utf-8") as fh:
            self.assertIn("create_app(warm_context=True)", fh.read())
        with open(srv.__file__, encoding="utf-8") as fh:
            self.assertIn("create_app(warm_context=True).run(", fh.read())


if __name__ == "__main__":
    unittest.main()
