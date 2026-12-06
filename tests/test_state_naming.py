r'''Tests for core.state (versioned stores) and core.naming (Down/Up naming +
parse_trade_group parity port).'''

import os
import shutil
import tempfile
import unittest
from unittest import mock

from core import naming, state


class _StableTmpTestCase(unittest.TestCase):
    """One stable temp dir per test (lesson from todo 2: a fresh mkdtemp per
    call makes internal paths diverge from the patched one)."""

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="ua_state_test_")
        self._patcher = mock.patch.object(state, "data_dir", lambda: self._tmp)
        self._patcher.start()

    def tearDown(self):
        self._patcher.stop()
        shutil.rmtree(self._tmp, ignore_errors=True)


class TestSentTrades(_StableTmpTestCase):
    def test_missing_file_starts_empty_with_message(self):
        with mock.patch.object(state, "log_fn") as p:
            self.assertEqual(state.load_sent_trades(), {})
        p.assert_any_call("Starting with empty trade history")

    def test_roundtrip(self):
        data = {"123": ["DownSTF1", "UpCH2"]}
        state.save_sent_trades(data)
        self.assertEqual(state.load_sent_trades(), data)

    def test_corrupt_json_warns_and_returns_empty(self):
        path = state.store_path(state.SENT_TRADES_FILE)
        with open(path, "w") as f:
            f.write("{not json")
        with mock.patch.object(state, "log_fn"):
            self.assertEqual(state.load_sent_trades(), {})

    def test_non_dict_warns_and_returns_empty(self):
        path = state.store_path(state.SENT_TRADES_FILE)
        with open(path, "w") as f:
            f.write("[1, 2]")
        with mock.patch.object(state, "log_fn"):
            self.assertEqual(state.load_sent_trades(), {})

    def test_save_retries_on_permission_error_then_succeeds(self):
        real_open = open
        calls = {"n": 0}

        def flaky_open(path, mode="r", *a, **k):
            if str(path).endswith(".tmp") and "w" in mode:
                calls["n"] += 1
                if calls["n"] < 3:
                    raise PermissionError("locked")
            return real_open(path, mode, *a, **k)

        with mock.patch("builtins.open", side_effect=flaky_open), \
                mock.patch("time.sleep") as sleeper:
            self.assertTrue(state.save_sent_trades({"1": ["x"]}))
            self.assertEqual(calls["n"], 3)
            self.assertEqual(sleeper.call_count, 2)

    def test_corrupt_main_recovers_from_backup(self):
        # .bak holds the last GOOD state, so it exists after the 2nd save
        state.save_sent_trades({"1": ["a"]})
        state.save_sent_trades({"1": ["a", "b"]})
        path = state.store_path(state.SENT_TRADES_FILE)
        with open(path, "w") as f:
            f.write("{not json")
        with mock.patch.object(state, "log_fn"):
            self.assertEqual(state.load_sent_trades(), {"1": ["a", "b"]})


class TestVersionedStores(_StableTmpTestCase):
    def test_trade_groups_roundtrip_has_schema_version(self):
        groups = [{"name": "DownSTF1", "offer": [], "require": [], "importance": 1000000000}]
        state.save_trade_groups(groups)
        with open(state.store_path(state.TRADE_GROUPS_FILE)) as f:
            import json
            doc = json.load(f)
        self.assertEqual(doc["schema_version"], 1)
        self.assertEqual(state.load_trade_groups(), groups)

    def test_session_sets_independent_and_clearable(self):
        state.toggle_session_ccid("upgrade", "cc-1", True)
        state.toggle_session_ccid("upgrade", "cc-2", True)
        state.toggle_session_ccid("hard", "cc-3", True)
        self.assertEqual(state.session_upgrade_ccids, {"cc-1", "cc-2"})
        self.assertEqual(state.session_hard_ccids, {"cc-3"})
        state.toggle_session_ccid("upgrade", "cc-1", False)
        self.assertEqual(state.session_upgrade_ccids, {"cc-2"})
        state.clear_session_exclusions()
        self.assertEqual(state.session_upgrade_ccids, set())
        self.assertEqual(state.session_hard_ccids, set())

    def test_corrupt_versioned_store_returns_default(self):
        path = state.store_path(state.TRADE_GROUPS_FILE)
        with open(path, "w") as f:
            f.write("nope")
        with mock.patch.object(state, "log_fn"):
            self.assertEqual(state.load_trade_groups(), [])


class TestNaming(unittest.TestCase):
    def test_acronyms_prefer_rolimons_then_matching_routility_then_full_name(self):
        item={'id':101,'name':'Golden Crown','acronym':' ROL '}
        row={'id':'101','acr':'RT'}
        self.assertEqual(naming.preferred_acronym(item,row),'ROL')
        item['acronym']='  '
        self.assertEqual(naming.preferred_acronym(item,row),'RT')
        self.assertEqual(naming.preferred_acronym(item,{'id':'202','acr':'WRONG'}),'')
        self.assertEqual(naming.down_name({**item,'acronym':naming.preferred_acronym(item,{})},1),'DownGoldenCrown1')
        item['is_bundle']=True
        self.assertEqual(naming.preferred_acronym(item,row),'')
        self.assertEqual(naming.preferred_acronym(item,{**row,'bundleId':'101'}),'RT')

    def test_down_name_uses_acronym(self):
        self.assertEqual(naming.down_name({"name": "Sparkle Time Fedora", "acronym": "STF"}, 4), "DownSTF4")

    def test_down_name_falls_back_to_sanitized_full_name(self):
        self.assertEqual(
            naming.down_name({"name": "Sparkle Time Fedora", "acronym": ""}, 2),
            "DownSparkleTimeFedora2",
        )

    def test_up_name(self):
        self.assertEqual(naming.up_name({"name": "Chestnut", "acronym": None}, 1), "UpChestnut1")

    def test_parse_trade_group_plain(self):
        self.assertEqual(naming.parse_trade_group("abc"), ("abc", 1000000000))

    def test_parse_trade_group_numbered(self):
        self.assertEqual(naming.parse_trade_group("abc3"), ("abc", 3))

    def test_parse_trade_group_upg_numbered_is_independent(self):
        self.assertEqual(naming.parse_trade_group("upg2"), ("upg2", 2))

    def test_parse_trade_group_upg_unnumbered(self):
        self.assertEqual(naming.parse_trade_group("upg"), ("upg", 1000000000))

    def test_digit_leading_names_get_letter_first_groups(self):
        # '8Bit...' sanitizes digit-first; without spelling out the 8 the
        # group regex would eat it as importance and collapse every 8Bit
        # item into one group (silently skipping their trades).
        n1 = naming.down_name({"name": "8Bit HP Bar", "acronym": ""}, 1)
        n2 = naming.down_name({"name": "8Bit Tabby Cat", "acronym": ""}, 1)
        self.assertEqual(n1, "DownEightBitHPBar1")
        self.assertEqual(naming.parse_trade_group(n1), ("DownEightBitHPBar", 1))
        self.assertNotEqual(naming.parse_trade_group(n1)[0],
                            naming.parse_trade_group(n2)[0])

    def test_digit_leading_acronym_gets_spelled_out(self):
        self.assertEqual(naming.down_name({"name": "x", "acronym": "8Bit"}, 1),
                         "DownEightBit1")


if __name__ == "__main__":
    unittest.main()
