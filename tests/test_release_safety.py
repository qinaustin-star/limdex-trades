"""Regression checks with synthetic profiles, no real account or browser data."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import config, updates
from webui import server


class ProfileSafety(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="Limdex café ")
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "data"
        self.dest = Path(temp.name) / "dist/data"
        self.source.mkdir()
        self.dest.parent.mkdir()
        self.enterContext(patch("sys.executable", str(self.dest.parent / updates.EXECUTABLE)))
        self.enterContext(patch("sys.frozen", True, create=True))

    def test_newer_source_cannot_replace_or_repopulate_existing_settings(self):
        self.dest.mkdir()
        current = self.dest / "config.json"
        current.write_bytes(b'{"app":{"theme":"dark","fixture":""}}')
        older = self.source / "config.json"
        older.write_bytes(b'{"app":{"theme":"light","fixture":"removed"}}')
        os.utime(current, (1600000000, 1600000000))
        saved = current.read_bytes()
        self.assertEqual(config.ensure_ready()["app"]["fixture"], "")
        self.assertEqual(current.read_bytes(), saved)
        os.utime(current, (1900000000, 1900000000))
        self.assertEqual(config.ensure_ready()["app"]["fixture"], "")
        self.assertEqual(current.read_bytes(), saved)

    def test_fresh_import_is_complete_and_runs_once(self):
        settings = self.source / "config.json"
        settings.write_bytes(b'{"app":{"theme":"dark"}}')
        (self.source / "saves").mkdir()
        (self.source / "saves/café.json").write_bytes(b"{}")
        self.assertEqual(config.ensure_ready()["app"]["theme"], "dark")
        self.assertEqual((self.dest / "saves/café.json").read_bytes(), b"{}")
        settings.write_bytes(b'{"app":{"theme":"light"}}')
        self.assertEqual(config.ensure_ready()["app"]["theme"], "dark")

    def test_corrupt_profiles_do_not_become_defaults_or_lose_originals(self):
        self.dest.mkdir()
        current = self.dest / "config.json"
        for data in (b"null", b"[]", b'{"app":[]}', b"{bad", bytes([255])):
            with self.subTest(data=data):
                current.write_bytes(data)
                with self.assertRaises(config.ConfigError):
                    config.ensure_ready()
                self.assertEqual(current.read_bytes(), data)

    def test_interrupted_copy_leaves_source_intact_and_allows_retry(self):
        settings = self.source / "config.json"
        settings.write_bytes(b'{"app":{"theme":"dark"}}')
        with patch("shutil.copy2", side_effect=OSError("locked")), self.assertRaises(OSError):
            config.ensure_ready()
        self.assertFalse((self.dest / "config.json").exists())
        self.assertFalse((self.dest / ".migrated-from-source-2").exists())
        self.assertEqual(config.ensure_ready()["app"]["theme"], "dark")
        self.assertEqual(settings.read_bytes(), (self.dest / "config.json").read_bytes())



class StartupSafety(unittest.TestCase):
    def setUp(self):
        import main
        self.main = main
        self.enterContext(patch("core.single_instance.acquire", return_value=1234))
        self.enterContext(patch.object(main, "_redirect_output_to_log"))
        self.enterContext(patch.object(main, "create_app"))
        self.enterContext(patch.object(main.threading, "Thread"))
        self.enterContext(patch.object(config, "ensure_ready", return_value={"app": {}}))
        self.dialog = self.enterContext(patch("ctypes.windll.user32.MessageBoxW"))
        self.server = self.enterContext(patch("werkzeug.serving.make_server"))
        self.enterContext(patch("core.single_instance.release"))

    def launch(self):
        self.main.main()

    def test_busy_port_explains_recovery(self):
        self.server.side_effect = SystemExit(1)
        self.launch()
        self.assertIn("port 5000", self.dialog.call_args.args[1])

    def test_missing_window_backend_closes_server_and_explains_recovery(self):
        with patch.dict("sys.modules", {"webview": None}):
            self.launch()
        self.server.return_value.shutdown.assert_called_once()
        self.server.return_value.server_close.assert_called_once()
        self.assertIn("WebView2", self.dialog.call_args.args[1])


class LocalBrowserSafety(unittest.TestCase):
    def test_writes_require_the_same_origin_including_the_port(self):
        app = server.create_app()
        app.add_url_rule("/fixture", "fixture", lambda: "ok", methods=["POST"])
        client = app.test_client()
        base = "http://127.0.0.1:5123"
        for headers in ({"Origin": base + "4"}, {"Origin": "null"}, {"Origin": "https://127.0.0.1:5123"},
                        {"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(headers=headers):
                self.assertEqual(client.post("/fixture", base_url=base, headers=headers).status_code, 403)
        for headers in ({}, {"Origin": base, "Sec-Fetch-Site": "same-origin"}):
            self.assertEqual(client.post("/fixture", base_url=base, headers=headers).status_code, 200)

    def test_local_views_are_not_embeddable_or_cached(self):
        app = server.create_app()
        app.add_url_rule("/fixture", "fixture", lambda: "ok")
        headers = app.test_client().get("/fixture").headers
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'", headers.get("Content-Security-Policy", ""))

    def test_offline_mode_preserves_all_loopback_restrictions(self):
        from core.offline_check import local_content
        app = server.create_app()
        app.add_url_rule("/fixture", "fixture", lambda: "ok")
        local_content(app)
        policy = app.test_client().get("/fixture").headers["Content-Security-Policy"]
        directives = {entry.strip() for entry in policy.split(";")}
        for rule in ("connect-src 'self'", "frame-src 'none'", "form-action 'self'",
                     "object-src 'none'", "frame-ancestors 'none'", "base-uri 'self'"):
            self.assertIn(rule, directives)

    def test_release_matches_changelog_and_is_newer_than_previous_build(self):
        self.assertGreater(tuple(map(int, updates.VERSION.split("."))), (0, 2, 0))
        notes = (Path(__file__).parents[1] / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertEqual(notes.splitlines()[2], "## " + updates.VERSION)
