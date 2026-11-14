import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import config


TB = {
    "credentials": {"roblox_cookie": "CK", "opt_secret": "TOTP", "roblox_cloud_api_key": "KEY"},
    "rolimons": {"roli_data": "RD", "roli_verification": "RV"},
    "google_sheets": {"sheet_id": "SHOULD_BE_DROPPED"},
    "sharking_mode": {"enabled": True},
    "trading_limits": {"only_one_trade_per_tradegroup": True, "max_trades_sent": 80},
    "delays": {"start_time_delay_minutes": 0, "between_trade_types_seconds": 1, "between_users_seconds": 5},
    "filters": {"owned_since_min_days": 2, "owned_since_max_days": 90, "last_online_max_days": 14},
    "discord": {"webhook_url": "https://discord.example/hook"},
}

UM = {
    "user_id": 1234567890,
    "ROBLOSECURITY_COOKIE": "SECOND_COOKIE_IGNORED",
    "robux": 0,
    "robux_group_amount": 10,
    "robux_tolerance_pct": 10,
    "upgrade_targets": {"3_items": "5-7%", "4_items": "6-8%"},
    "blacklisted_ids": [101],
    "blacklisted_ccids": ["00000000-0000-4000-8000-000000000001"],
    "whitelisted_ccids": [],
    "whitelisted_ids": [],
    "include_unassigned_demand": False,
    "exclude_bundles": True,
    "max_target_value": 60000,
    "prioritize_rap_over_demand": False,
    "max_item_percentage": 70,
    "drop_detection": {"enabled": True, "price_ranges": {"0-5000": 50}},
}


class TestMigration(unittest.TestCase):
    def test_full_mapping(self):
        cfg, warnings = config.migrate({"trade_bot": TB, "upgrade_maker": UM})
        self.assertEqual(cfg["credentials"]["roblox_cookie"], "CK")
        self.assertEqual(cfg["credentials"]["opt_secret"], "TOTP")
        self.assertEqual(cfg["rolimons"]["roli_data"], "RD")
        self.assertEqual(cfg["trading_limits"]["max_trades_sent"], 80)
        self.assertEqual(cfg["delays"]["between_users_seconds"], 5)
        self.assertEqual(cfg["filters"]["last_online_max_days"], 14)
        self.assertEqual(cfg["discord"]["webhook_url"], "https://discord.example/hook")
        up = cfg["finders"]["upgrade"]
        self.assertEqual(up["blacklisted_ccids"], ["00000000-0000-4000-8000-000000000001"])
        self.assertEqual(up["max_item_percentage"], 70)
        self.assertEqual(cfg["drop_detection"]["price_ranges"]["0-5000"], 50)
        self.assertEqual(cfg["app"]["user_id"], 1234567890)
        self.assertNotIn("google_sheets", cfg)
        self.assertNotIn("sharking_mode", cfg)
        # second cookie never leaks into credentials
        self.assertNotIn("SECOND_COOKIE_IGNORED", json.dumps(cfg))
        self.assertEqual(warnings, [])

    def test_missing_sources_defaults_with_warnings(self):
        cfg, warnings = config.migrate({"trade_bot": None, "upgrade_maker": None})
        self.assertEqual(cfg["credentials"]["roblox_cookie"], "")
        self.assertEqual(len(warnings), 2)

    def test_sources_not_mutated(self):
        tb = json.loads(json.dumps(TB))
        um = json.loads(json.dumps(UM))
        config.migrate({"trade_bot": tb, "upgrade_maker": um})
        self.assertEqual(tb, TB)
        self.assertEqual(um, UM)


class TestEnsureReady(unittest.TestCase):
    def setUp(self):
        self._dd = config.data_dir
        self._tmp = tempfile.mkdtemp()
        config.data_dir = lambda: self._tmp

    def tearDown(self):
        config.data_dir = self._dd

    def test_first_run_writes_then_idempotent(self):
        cfg1 = config.ensure_ready()
        path = config.config_path()
        self.assertTrue(os.path.isfile(path))
        mtime = os.path.getmtime(path)
        cfg2 = config.ensure_ready()
        self.assertEqual(cfg1["schema_version"], 1)
        self.assertEqual(os.path.getmtime(path), mtime)  # untouched on second call

    def test_corrupt_config_raises_without_overwrite(self):
        path = config.config_path()
        with open(path, "w") as f:
            f.write("{broken json")
        with self.assertRaises(config.ConfigError):
            config.ensure_ready()
        with open(path) as f:
            self.assertEqual(f.read(), "{broken json")  # not overwritten

    def test_save_roundtrip(self):
        cfg = config.ensure_ready()
        cfg["trading_limits"]["max_trades_sent"] = 42
        config.save_config(cfg)
        self.assertEqual(config.ensure_ready()["trading_limits"]["max_trades_sent"], 42)

    def test_old_config_gains_new_defaults_and_hoists_drop_detection(self):
        path = config.config_path()
        old = {
            "schema_version": 1,
            "credentials": {"roblox_cookie": "KEEP"},
            "finders": {
                "combo": {"drop_detection": {"enabled": False,
                                              "price_ranges": {"0-5000": 77}}},
                "upgrade": {},
            },
            "app": {"user_id": 7},
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(old, f)
        cfg = config.ensure_ready()
        # saved values survive
        self.assertEqual(cfg["credentials"]["roblox_cookie"], "KEEP")
        self.assertEqual(cfg["app"]["user_id"], 7)
        # new default keys appear (S1 merge)
        self.assertIn("drop_detection", cfg)
        self.assertEqual(cfg["finders"]["upgrade"]["max_target_value"], 60000)
        # downgrade finder block + on-hold toggle delivered by merge
        self.assertEqual(cfg["finders"]["combo"]["blacklisted_ids"], [])
        self.assertEqual(cfg["finders"]["combo"]["whitelisted_ids"], [])
        self.assertIsNone(cfg["finders"]["combo"]["max_item_value"])
        self.assertFalse(cfg["finders"]["combo"]["exclude_bundles"])
        self.assertFalse(cfg["finders"]["upgrade"]["include_on_hold"])
        # legacy finder-level drop_detection hoisted to shared root
        self.assertFalse(cfg["drop_detection"]["enabled"])
        self.assertEqual(cfg["drop_detection"]["price_ranges"]["0-5000"], 77)
        self.assertNotIn("drop_detection", cfg["finders"]["upgrade"])


if __name__ == "__main__":
    unittest.main()


