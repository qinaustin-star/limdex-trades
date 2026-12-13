import json
import tempfile
import unittest
from pathlib import Path

from core import state


class HistoryCompatibilityTests(unittest.TestCase):
    def test_views_classify_without_mutating_raw_mixed_records(self):
        legacy = "UpSTF2~RT-USD~7:SKIPPED"
        structured = {"f": "recipe-1", "g": "UpSTF", "k": "sent",
                      "t": 123, "extra": "preserve"}
        before = json.loads(json.dumps([legacy, structured]))
        old_view = state.history_view(legacy)
        new_view = state.history_view(structured)
        self.assertTrue(old_view["is_skipped"])
        self.assertEqual(old_view["group"], "UpSTF")
        self.assertTrue(state.history_matches(old_view, "UpSTF2~RT-V~1", "recipe-1"))
        self.assertEqual(new_view["fingerprint"], "recipe-1")
        self.assertFalse(new_view["is_skipped"])
        self.assertTrue(state.history_view("*")["is_excluded"])
        self.assertEqual([legacy, structured], before)

    def test_mixed_raw_records_round_trip_unchanged(self):
        raw = ["DownALP1:SKIPPED", {"f": "sig", "g": "DownALP", "k": "sent",
                                     "t": 456, "extra": 9}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.json"
            self.assertTrue(state.save_sent_trades({"1": raw}, str(path)))
            loaded = state.load_sent_trades(str(path))
            self.assertEqual(loaded["1"], raw)


if __name__ == "__main__":
    unittest.main()
