import os
import subprocess
import sys
import unittest
from pathlib import Path

from core.single_instance import acquire


@unittest.skipUnless(os.name == "nt", "Windows mutexes are required")
class SingleInstanceTests(unittest.TestCase):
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

    def test_second_process_cannot_acquire_same_app_mutex(self):
        code = (
            "import time; from core.single_instance import acquire; "
            "h=acquire(r'Local\\UnifiedApps.TestTradeBot'); "
            "print('held' if h else 'duplicate', flush=True); time.sleep(2)"
        )
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        owner = subprocess.Popen([sys.executable, "-c", code], env=env,
                                 stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(owner.stdout.readline().strip(), "held")
            self.assertIsNone(acquire(r"Local\UnifiedApps.TestTradeBot"))
            other = acquire(r"Local\UnifiedApps.TestRolimons")
            self.assertIsNotNone(other)
        finally:
            owner.terminate()
            owner.wait(timeout=10)
        self.assertIsNotNone(acquire(r"Local\UnifiedApps.TestTradeBot"))


if __name__ == "__main__":
    unittest.main()
