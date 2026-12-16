import os
import subprocess
import sys
import unittest
import uuid
from unittest import mock
from pathlib import Path

from core.single_instance import acquire, release


@unittest.skipUnless(os.name == "nt", "Windows mutexes are required")
class SingleInstanceTests(unittest.TestCase):
    def test_release_allows_another_process_to_start_while_owner_is_alive(self):
        name = rf"Local\UnifiedApps.TestExplicitRelease.{uuid.uuid4().hex}"
        handle = acquire(name)
        self.assertIsNotNone(handle)
        release(handle)
        code = (
            "import sys; from core.single_instance import acquire, release; "
            "h = acquire(sys.argv[1]); print(bool(h)); release(h)"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, name],
            env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1])),
            capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "True")

    def test_startup_failure_releases_guard_before_showing_error(self):
        import main
        events = []
        with mock.patch("core.single_instance.acquire", return_value=1234), \
             mock.patch("core.single_instance.release", side_effect=lambda h: events.append("release")), \
             mock.patch.object(main, "_run_app", side_effect=RuntimeError("fixture startup failure")), \
             mock.patch.object(main.logging, "exception"), \
             mock.patch.object(main.ctypes.windll.user32, "MessageBoxW",
                               side_effect=lambda *args: events.append("dialog")):
            main.main()
        self.assertEqual(events, ["release", "dialog"])
        self.assertIsNone(main._single_instance_handle)

    def test_native_startup_failure_closes_the_server(self):
        import main
        server = mock.Mock()
        webview = mock.Mock()
        webview.create_window.side_effect = RuntimeError("fixture renderer failure")
        with mock.patch.dict(sys.modules, {"webview": webview}), \
             mock.patch.object(main, "_redirect_output_to_log"), \
             mock.patch("core.config.ensure_ready", return_value={}), \
             mock.patch.object(main, "create_app"), \
             mock.patch("werkzeug.serving.make_server", return_value=server), \
             mock.patch.object(main.threading, "Thread"), \
             mock.patch.object(main.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "fixture renderer failure"):
                main._run_app()
        server.shutdown.assert_called_once_with()
        server.server_close.assert_called_once_with()

    def test_app_names_are_isolated(self):
        self.assertNotEqual(r"Local\UnifiedApps.TradeBot",
                            r"Local\UnifiedApps.Rolimons")

    def test_startup_guards_before_logging_or_config_and_does_not_kill_port_owner(self):
        source = (Path(__file__).resolve().parents[1] / "main.py").read_text(
            encoding="utf-8")
        body = source.split("def main():", 1)[1].split(
            "\n\nif __name__ ==", 1)[0]
        self.assertLess(body.index("acquire("), body.index("_redirect_output_to_log()"))
        self.assertNotIn("ensure_ready()", body[:body.index("_redirect_output_to_log()")])
        self.assertNotIn("taskkill", source)
        self.assertNotIn("_free_port", source)

    def _acquire_for_test(self, name):
        handle = acquire(name)
        if handle:
            self.addCleanup(release, handle)
        return handle

    def test_second_process_cannot_acquire_same_app_mutex(self):
        name = rf"Local\UnifiedApps.TestTrades.{uuid.uuid4().hex}"
        # Keep the owner alive until the parent closes the pipe. Terminating
        # a virtual environment launcher can leave its Python child running.
        code = (
            "import sys; from core.single_instance import acquire; "
            "h = acquire(sys.argv[1]); "
            "print('held' if h else 'duplicate', flush=True); sys.stdin.read()"
        )
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        with subprocess.Popen([sys.executable, "-c", code, name], env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True) as owner:
            try:
                self.assertEqual(owner.stdout.readline().strip(), "held")
                self.assertIsNone(self._acquire_for_test(name))
                self.assertIsNotNone(self._acquire_for_test(name + ".other"))
            finally:
                owner.stdin.close()
                try:
                    owner.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    owner.kill()
                    raise
            self.assertEqual(owner.returncode, 0)
        self.assertIsNotNone(self._acquire_for_test(name))


if __name__ == "__main__":
    unittest.main()
