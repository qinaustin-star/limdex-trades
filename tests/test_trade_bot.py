"""Tests for executor.trade_bot - local groups, pick_ccids, run flow."""
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from core import state
from core.roblox_api import RobloxClient
from executor.trade_bot import TradeBotService

CFG = {
    "trading_limits": {"only_one_trade_per_tradegroup": True, "max_trades_sent": None},
    "delays": {"start_time_delay_minutes": 0, "between_trade_types_seconds": 0,
               "between_users_seconds": 0},
    "filters": {"owned_since_min_days": 2, "owned_since_max_days": 900,
                "last_online_max_days": 140},
    "discord": {"webhook_url": ""},
}


class _StableTmpTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._patcher = mock.patch.object(state, "data_dir", lambda: self._tmp)
        self._patcher.start()

    def tearDown(self):
        self._patcher.stop()
        shutil.rmtree(self._tmp, ignore_errors=True)


class FakeClient:
    def __init__(self):
        self.sent = []

    def get_user_id(self):
        return 111

    def iter_tradable_items(self, user_id):
        yield {"itemTarget": {"targetId": 50}, "collectibleItemInstanceId": "cc-1",
               "isOnHold": False}
        yield {"itemTarget": {"targetId": 50}, "collectibleItemInstanceId": "cc-2",
               "isOnHold": True}

    def fetch_cloud_v2_inventory(self, uid):
        raise AssertionError("network call in test")

    def fetch_own_collectibles(self, uid):
        return []

    def execute_trade_send(self, payload, username, uid, ttype, record_sent, record_skipped,
                            ccid_labels=None):
        self.sent.append((username, ttype))
        record_sent(uid, ttype)
        return True


class _ResultClient(FakeClient):
    """execute_trade_send returns canned results without recording anything."""

    def __init__(self, results):
        super().__init__()
        self.results = list(results)

    def execute_trade_send(self, payload, username, uid, ttype, record_sent,
                           record_skipped, ccid_labels=None):
        self.sent.append((username, ttype))
        return self.results.pop(0) if self.results else False


def _seed_group(name="DownTest1"):
    state.save_trade_groups([{
        "name": name, "offer": {"50": 1}, "require": {"60": 1},
        "offer_robux": 0, "require_robux": 0}])


OWNERS = [{"user_id": 222, "username": "bob", "days_owned": 5.0,
           "last_online_days": 1.0, "uaid": "u-9"}]


class TestTradeBot(_StableTmpTestCase):
    def _svc(self):
        client = FakeClient()
        return TradeBotService(client, CFG, log_fn=lambda m: None), client

    def test_local_groups_become_trade_types(self):
        _seed_group()
        svc, _ = self._svc()
        tt = svc.generate_trade_types()
        self.assertEqual(len(tt), 1)
        self.assertEqual(tt[0]["required_items"], {60: 1})
        self.assertEqual(tt[0]["config_name"], "DownTest1")

    def test_pick_ccids_rotation_and_hold_skip(self):
        svc, _ = self._svc()
        svc.fetch_own_inventory()  # sets your_user_id via client
        self.assertEqual(svc._pick_ccids(50, 1), ["cc-1"])  # cc-2 on hold
        self.assertIsNone(svc._pick_ccids(50, 2))           # only 1 available

    def test_sync_hold_blacklist_replaces_stale_entries(self):
        svc, _ = self._svc()
        svc.fetch_own_inventory()
        svc.ccid_on_hold_blacklist.add("cc-9")  # stale: hold cleared earlier
        svc._sync_hold_blacklist()
        self.assertEqual(svc.ccid_on_hold_blacklist, {"cc-2"})

    def test_inventory_keys_are_int_even_when_api_returns_strings(self):
        # Regression: v2 API sends targetId as STRING; groups use INT keys.
        # Main.py:381 parity - without the int() conversion every real send
        # died with "Insufficient available CCIDs".
        class StrClient(FakeClient):
            def iter_tradable_items(self, user_id):
                yield {"itemTarget": {"targetId": "50"},
                       "collectibleItemInstanceId": "cc-s", "isOnHold": False}
        svc, _ = self._svc()
        svc._client_override = None
        svc.client = StrClient()
        svc.fetch_own_inventory()
        self.assertEqual(list(svc.user_ccids.keys()), [50])
        self.assertEqual(svc.user_ccids[50], [{"ccid": "cc-s"}])

    def test_hard_blacklist_filtered_from_pool(self):
        state.toggle_session_ccid("hard", "cc-1", True)
        self.addCleanup(state.clear_session_exclusions)
        svc, _ = self._svc()
        svc.fetch_own_inventory()
        svc.filter_blacklisted_ccids()
        self.assertEqual(svc.user_ccids.get(50), [{"ccid": "cc-2"}])  # hold copy stays; skipped at pick

    def test_owner_cache_roundtrip(self):
        svc, _ = self._svc()
        with mock.patch.object(svc, "_get_item_owners_api", return_value=[{"x": 1}]):
            first = svc._get_raw_item_owners(60)
            again = svc._get_raw_item_owners(60)
        self.assertEqual(first, again)
        self.assertTrue(os.path.exists(
            state.store_path(os.path.join("item caches", "owners_cache_60.json"))))

    def test_get_item_owners_filters_window(self):
        svc, _ = self._svc()
        owners = [{"user_id": 1, "username": "a", "days_owned": 5.0,
                   "last_online_days": 1.0, "uaid": "u1"},
                  {"user_id": 2, "username": "b", "days_owned": 50.0,
                   "last_online_days": 200.0, "uaid": "u2"}]
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=owners):
            out = svc.get_item_owners(60)  # window 2..900d, online<=140d
        self.assertEqual([o["user_id"] for o in out], [1])

    def test_run_dry_run_completes_without_sending(self):
        _seed_group()
        svc, client = self._svc()
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=OWNERS):
            svc.run(dry_run=True)
        self.assertEqual(client.sent, [])
        self.assertFalse(svc.status()["running"])

    def test_run_preserves_session_exclusions(self):
        _seed_group()
        state.clear_session_exclusions()
        self.addCleanup(state.clear_session_exclusions)
        state.toggle_session_ccid("hard", "cc-1", True)
        state.toggle_session_ccid("upgrade", "cc-9", True)
        state.session_hold_included.add("cc-h")
        state.session_upgrade_hold_included.add("cc-uh")
        svc, _ = self._svc()
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=OWNERS), \
             mock.patch.object(svc, "live_webhook"):
            svc.run(dry_run=True)
        self.assertEqual(state.session_hard_ccids, {"cc-1"})
        self.assertEqual(state.session_upgrade_ccids, {"cc-9"})
        self.assertEqual(state.session_hold_included, {"cc-h"})
        self.assertEqual(state.session_upgrade_hold_included, {"cc-uh"})
        self.assertEqual(svc.user_ccids.get(50), [{"ccid": "cc-2"}])
        self.assertIsNone(svc._pick_ccids(50, 1))

    def test_upgrade_exclusion_leaves_sender_pool_alone(self):
        _seed_group()
        state.clear_session_exclusions()
        self.addCleanup(state.clear_session_exclusions)
        state.toggle_session_ccid("upgrade", "cc-1", True)
        svc, _ = self._svc()
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=OWNERS), \
             mock.patch.object(svc, "live_webhook"):
            svc.run(dry_run=True)
        self.assertEqual(state.session_upgrade_ccids, {"cc-1"})
        self.assertEqual(state.session_hard_ccids, set())
        self.assertEqual(svc.user_ccids.get(50),
                         [{"ccid": "cc-1"}, {"ccid": "cc-2"}])
        self.assertEqual(svc._pick_ccids(50, 1), ["cc-1"])

    def test_auth_failure_preserves_session_exclusions(self):
        state.clear_session_exclusions()
        self.addCleanup(state.clear_session_exclusions)
        state.toggle_session_ccid("hard", "cc-1", True)
        state.toggle_session_ccid("upgrade", "cc-9", True)
        state.session_hold_included.add("cc-h")
        state.session_upgrade_hold_included.add("cc-uh")
        client = FakeClient()
        client.get_user_id = lambda: None
        svc = TradeBotService(client, CFG, log_fn=lambda m: None)
        with mock.patch.object(svc, "live_webhook"):
            svc.run(dry_run=True)
        self.assertEqual(svc.status()["phase"], "done")
        self.assertEqual(state.session_hard_ccids, {"cc-1"})
        self.assertEqual(state.session_upgrade_ccids, {"cc-9"})
        self.assertEqual(state.session_hold_included, {"cc-h"})
        self.assertEqual(state.session_upgrade_hold_included, {"cc-uh"})

    def test_run_real_send_records_history(self):
        _seed_group()
        svc, client = self._svc()
        inv = lambda uid: [{"uaid": "u-9", "ccid": "t-cc-1"}]
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=OWNERS), \
             mock.patch.object(client, "fetch_cloud_v2_inventory", side_effect=inv):
            svc.run(max_trades_sent=1)
        self.assertEqual(len(client.sent), 1)
        store = state.load_sent_trades()
        self.assertTrue(any(e.get("g") == "DownTest" and e.get("k") == "sent"
                            for e in store.get("222", [])))

    def test_run_falls_back_to_configured_cap(self):
        # UI passes max_trades_sent=None -> config cap must apply (was unlimited)
        _seed_group()
        owners = OWNERS + [{"user_id": 333, "username": "carl", "days_owned": 6.0,
                            "last_online_days": 2.0, "uaid": "u-10"}]

        class TwoCopyClient(FakeClient):
            def iter_tradable_items(self, user_id):
                yield {"itemTarget": {"targetId": 50}, "collectibleItemInstanceId": "cc-1",
                       "isOnHold": False}
                yield {"itemTarget": {"targetId": 50}, "collectibleItemInstanceId": "cc-2",
                       "isOnHold": False}

        client = TwoCopyClient()
        svc = TradeBotService(client, {**CFG, "trading_limits": {**CFG["trading_limits"],
                                                                 "max_trades_sent": 1}},
                              log_fn=lambda m: None)
        inv = lambda uid: [{"uaid": "u-9", "ccid": "t-cc-1"}] if uid == 222 \
            else [{"uaid": "u-10", "ccid": "t-cc-2"}]
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=owners), \
             mock.patch.object(client, "fetch_cloud_v2_inventory", side_effect=inv):
            svc.run(max_trades_sent=None)
        self.assertEqual(len(client.sent), 1)  # capped by config despite 2 candidates

    def test_cap_change_mid_run_applies_live(self):
        # the popup button rewrites the config mid-run; the running bot must
        # pick it up (live cap) instead of using the __init__ snapshot
        _seed_group()
        owners = OWNERS + [{"user_id": 333, "username": "carl", "days_owned": 6.0,
                            "last_online_days": 2.0, "uaid": "u-10"}]
        svc_holder = {}

        class TwoCopyClient(FakeClient):
            def iter_tradable_items(self, user_id):
                yield {"itemTarget": {"targetId": 50}, "collectibleItemInstanceId": "cc-1",
                       "isOnHold": False}
                yield {"itemTarget": {"targetId": 50}, "collectibleItemInstanceId": "cc-2",
                       "isOnHold": False}

            def execute_trade_send(self, payload, username, uid, ttype, record_sent,
                                   record_skipped, ccid_labels=None):
                r = super().execute_trade_send(payload, username, uid, ttype,
                                               record_sent, record_skipped,
                                               ccid_labels=ccid_labels)
                svc_holder["svc"].cfg["trading_limits"]["max_trades_sent"] = 1
                return r

        client = TwoCopyClient()
        svc = TradeBotService(client, {**CFG, "trading_limits": {**CFG["trading_limits"],
                                                                 "max_trades_sent": 2}},
                              log_fn=lambda m: None)
        svc_holder["svc"] = svc
        inv = lambda uid: [{"uaid": "u-9", "ccid": "t-cc-1"}] if uid == 222 \
            else [{"uaid": "u-10", "ccid": "t-cc-2"}]
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=owners), \
             mock.patch.object(client, "fetch_cloud_v2_inventory", side_effect=inv):
            svc.run(max_trades_sent=None)
        self.assertEqual(len(client.sent), 1)  # live cap flip stopped the run at 1

    def test_run_file_based_cap_counts_history(self):
        # toggle on: sent_trades.json history counts toward max_trades_sent
        _seed_group()
        state.save_sent_trades({"999": ["DownTest1", "DownTest1", "DownTest1"]})  # 3 historical, other user (dedup must not mask cap)

        class TwoCopyClient(FakeClient):
            def iter_tradable_items(self, user_id):
                yield {"itemTarget": {"targetId": 50}, "collectibleItemInstanceId": "cc-1",
                       "isOnHold": False}
                yield {"itemTarget": {"targetId": 50}, "collectibleItemInstanceId": "cc-2",
                       "isOnHold": False}

        owners = OWNERS + [{"user_id": 333, "username": "carl", "days_owned": 6.0,
                            "last_online_days": 2.0, "uaid": "u-10"}]
        cfg = {**CFG, "trading_limits": {**CFG["trading_limits"], "max_trades_from_file": True}}
        client = TwoCopyClient()
        svc = TradeBotService(client, cfg, log_fn=lambda m: None)
        inv = lambda uid: [{"uaid": "u-9", "ccid": "t-cc-1"}] if uid == 222 \
            else [{"uaid": "u-10", "ccid": "t-cc-2"}]
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=owners), \
             mock.patch.object(client, "fetch_cloud_v2_inventory", side_effect=inv):
            svc.run(max_trades_sent=3)
        self.assertEqual(client.sent, [])  # 3 historical + 0 this run >= 3 -> zero sends

    def test_run_file_based_cap_off_ignores_history(self):
        # toggle off (default): same history does NOT count toward the cap
        _seed_group()
        state.save_sent_trades({"999": ["DownTest1", "DownTest1", "DownTest1"]})

        class TwoCopyClient(FakeClient):
            def iter_tradable_items(self, user_id):
                yield {"itemTarget": {"targetId": 50}, "collectibleItemInstanceId": "cc-1",
                       "isOnHold": False}
                yield {"itemTarget": {"targetId": 50}, "collectibleItemInstanceId": "cc-2",
                       "isOnHold": False}

        owners = OWNERS + [{"user_id": 333, "username": "carl", "days_owned": 6.0,
                            "last_online_days": 2.0, "uaid": "u-10"}]
        client = TwoCopyClient()
        svc = TradeBotService(client, CFG, log_fn=lambda m: None)
        inv = lambda uid: [{"uaid": "u-9", "ccid": "t-cc-1"}] if uid == 222 \
            else [{"uaid": "u-10", "ccid": "t-cc-2"}]
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=owners), \
             mock.patch.object(client, "fetch_cloud_v2_inventory", side_effect=inv):
            svc.run(max_trades_sent=3)
        self.assertEqual(len(client.sent), 2)  # cap counts only this run

    def test_fingerprint_dedup_skips_matching_sig(self):
        _seed_group()
        svc, client = self._svc()
        tt = svc.generate_trade_types()
        sig = tt[0]["sig"]
        svc.sent_trades = {"222": [{"f": sig, "g": "DownTest", "k": "sent", "t": 0.0}]}
        svc.only_one_trade_per_tradegroup = False
        cb = []
        ok = svc.send_trade(222, "bob", {}, "DownTest1", tt,
                            dry_run=True, status_cb=lambda k, d="": cb.append((k, d)))
        self.assertFalse(ok)
        self.assertEqual(cb, [("skipped", "already sent or skipped earlier")])

    def test_fingerprint_dedup_edited_group_resends(self):
        # an edited group gets a NEW fingerprint -> history no longer matches
        _seed_group()
        svc, client = self._svc()
        tt = svc.generate_trade_types()
        svc.sent_trades = {"222": [{"f": "ffffffffff"[:9] + ("0" if tt[0]["sig"][-1] != "0" else "1"),
                                    "g": "DownTest", "k": "sent", "t": 0.0}]}
        svc.only_one_trade_per_tradegroup = False
        self.assertTrue(svc.send_trade(222, "bob", {}, "DownTest1", tt, dry_run=True))

    def test_run_prunes_history_for_edited_or_deleted_groups(self):
        _seed_group()
        svc, client = self._svc()
        sig = svc.generate_trade_types()[0]["sig"]
        stale = sig[:-1] + ("0" if sig[-1] != "0" else "1")
        state.save_sent_trades({
            "222": [{"f": sig, "g": "DownTest", "k": "sent", "t": 0.0},
                    {"f": stale, "g": "Gone", "k": "sent", "t": 0.0}],
            "333": ["OldGroup"]})
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=[]):
            svc.run(max_trades_sent=5)
        store = state.load_sent_trades()
        self.assertEqual(list(store.keys()), ["222"])
        self.assertEqual(len(store["222"]), 1)

    def test_run_unlimited_when_config_cap_absent(self):
        _seed_group()
        owners = OWNERS + [{"user_id": 333, "username": "carl", "days_owned": 6.0,
                            "last_online_days": 2.0, "uaid": "u-10"}]

        class TwoCopyClient(FakeClient):
            def iter_tradable_items(self, user_id):
                yield {"itemTarget": {"targetId": 50}, "collectibleItemInstanceId": "cc-1",
                       "isOnHold": False}
                yield {"itemTarget": {"targetId": 50}, "collectibleItemInstanceId": "cc-2",
                       "isOnHold": False}

        svc, client = self._svc()  # CFG cap is None -> both candidates processed
        svc.client = client = TwoCopyClient()
        inv = lambda uid: [{"uaid": "u-9", "ccid": "t-cc-1"}] if uid == 222 \
            else [{"uaid": "u-10", "ccid": "t-cc-2"}]
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=owners), \
             mock.patch.object(client, "fetch_cloud_v2_inventory", side_effect=inv):
            svc.run(max_trades_sent=None)
        self.assertEqual(len(client.sent), 2)

    def _two_owners(self):
        return OWNERS + [{"user_id": 333, "username": "carl", "days_owned": 6.0,
                          "last_online_days": 2.0, "uaid": "u-10"}]

    def _two_user_inv(self, uid):
        return [{"uaid": "u-9", "ccid": "t-cc-1"}] if uid == 222 \
            else [{"uaid": "u-10", "ccid": "t-cc-2"}]

    def test_code14_initial_result_is_terminal(self):
        """An initial TRADE_LIMIT must stop the run - no next trade or user."""
        _seed_group()
        client = _ResultClient(["TRADE_LIMIT"])
        svc = TradeBotService(client, CFG, log_fn=lambda m: None)
        with mock.patch.object(svc, "_get_raw_item_owners",
                               return_value=self._two_owners()), \
             mock.patch.object(client, "fetch_cloud_v2_inventory",
                               side_effect=self._two_user_inv), \
             mock.patch.object(svc, "live_webhook") as hook:
            svc.run(max_trades_sent=5)
        self.assertEqual(len(client.sent), 1)
        st = svc.status()
        self.assertEqual(st["phase"], "done")
        self.assertEqual(st["summary"], "Stopped: Roblox trade limit reached")
        titles = [c.args[0] for c in hook.call_args_list if c.args]
        self.assertIn("Roblox Trade Limit Reached", titles)
        self.assertNotIn("Run Finished", titles)

    def test_code14_after_generic_429_retry_is_terminal(self):
        """A TRADE_LIMIT arriving after a generic-429 retry converges on the
        same terminal branch instead of falling through to the next user."""
        _seed_group()
        client = _ResultClient(["TOO_MANY_REQUESTS", "TRADE_LIMIT"])
        svc = TradeBotService(client, CFG, log_fn=lambda m: None)
        with mock.patch.object(svc, "_stoppable_sleep"), \
             mock.patch.object(svc, "_get_raw_item_owners",
                               return_value=self._two_owners()), \
             mock.patch.object(client, "fetch_cloud_v2_inventory",
                               side_effect=self._two_user_inv), \
             mock.patch.object(svc, "live_webhook") as hook:
            svc.run(max_trades_sent=5)
        self.assertEqual(len(client.sent), 2)
        st = svc.status()
        self.assertEqual(st["phase"], "done")
        self.assertEqual(st["summary"], "Stopped: Roblox trade limit reached")
        titles = [c.args[0] for c in hook.call_args_list if c.args]
        self.assertIn("Roblox Trade Limit Reached", titles)
        self.assertNotIn("Run Finished", titles)

    def test_generic_429_retry_still_succeeds(self):
        """Generic 429 retry behavior is unchanged: retry -> success."""
        _seed_group()
        client = _ResultClient(["TOO_MANY_REQUESTS", True])
        svc = TradeBotService(client, CFG, log_fn=lambda m: None)
        sent_ok = []

        orig = client.execute_trade_send

        def wrapped(payload, username, uid, ttype, record_sent, record_skipped,
                    ccid_labels=None):
            r = orig(payload, username, uid, ttype, record_sent, record_skipped,
                     ccid_labels=ccid_labels)
            if r is True:
                sent_ok.append(ttype)
            return r

        with mock.patch.object(svc, "_stoppable_sleep"), \
             mock.patch.object(svc, "_get_raw_item_owners", return_value=OWNERS), \
             mock.patch.object(client, "fetch_cloud_v2_inventory",
                               side_effect=self._two_user_inv), \
             mock.patch.object(client, "execute_trade_send",
                               side_effect=wrapped):
            svc.run(max_trades_sent=5)
        self.assertEqual(len(client.sent), 2)
        self.assertEqual(sent_ok, ["DownTest1"])
        self.assertEqual(svc.status()["summary"], "Done · sent 1")

    def _send_ready_svc(self, client):
        _seed_group()
        svc = TradeBotService(client, CFG, log_fn=lambda m: None)
        svc.fetch_own_inventory()
        svc.your_user_id = 111
        return svc, svc.generate_trade_types()

    def test_success_consumes_offered_ccids(self):
        """Sent copies leave the pool: the next candidate cannot reuse cc-1."""
        svc, tt = self._send_ready_svc(FakeClient())
        client = svc.client
        with mock.patch.object(client, "fetch_cloud_v2_inventory",
                               return_value=[{"uaid": "u-9", "ccid": "t-cc-1"}]):
            self.assertTrue(svc.send_trade(222, "bob", ["u-9"], "DownTest1", tt))
        self.assertEqual(svc.user_ccids[50], [{"ccid": "cc-2"}])

        with mock.patch.object(client, "fetch_cloud_v2_inventory",
                               return_value=[{"uaid": "u-10", "ccid": "t-cc-2"}]):
            ok = svc.send_trade(333, "carl", ["u-10"], "DownTest1", tt)
        self.assertFalse(ok)
        self.assertEqual(len(client.sent), 1)

    def test_rejection_and_nonbool_results_preserve_ccid_pool(self):
        """False / TRADE_LIMIT / TOO_MANY_REQUESTS never remove offered copies."""
        client = _ResultClient([False, "TRADE_LIMIT", "TOO_MANY_REQUESTS"])
        svc, tt = self._send_ready_svc(client)
        with mock.patch.object(client, "fetch_cloud_v2_inventory",
                               return_value=[{"uaid": "u-9", "ccid": "t-cc-1"}]):
            self.assertFalse(svc.send_trade(222, "bob", ["u-9"], "DownTest1", tt))
            self.assertEqual(svc.send_trade(333, "carl", ["u-9"], "DownTest1", tt),
                             "TRADE_LIMIT")
            self.assertEqual(svc.send_trade(444, "dan", ["u-9"], "DownTest1", tt),
                             "TOO_MANY_REQUESTS")
        ccids = sorted(e["ccid"] for e in svc.user_ccids[50])
        self.assertEqual(ccids, ["cc-1", "cc-2"])

    def test_dry_run_preserves_ccid_pool(self):
        svc, tt = self._send_ready_svc(FakeClient())
        self.assertTrue(svc.send_trade(222, "bob", ["u-9"], "DownTest1", tt,
                                       dry_run=True))
        self.assertEqual(len(svc.user_ccids[50]), 2)

    def test_success_consumes_only_the_picked_ccid(self):
        """2 free + 1 held: exactly the offered copy leaves the pool and the
        next user's send offers the remaining free copy, never a held one."""
        _seed_group()

        class ThreeCopyClient(FakeClient):
            def __init__(self):
                super().__init__()
                self.payloads = []

            def iter_tradable_items(self, user_id):
                yield {"itemTarget": {"targetId": 50},
                       "collectibleItemInstanceId": "cc-1", "isOnHold": False}
                yield {"itemTarget": {"targetId": 50},
                       "collectibleItemInstanceId": "cc-2", "isOnHold": True}
                yield {"itemTarget": {"targetId": 50},
                       "collectibleItemInstanceId": "cc-3", "isOnHold": False}

            def execute_trade_send(self, payload, username, uid, ttype,
                                   record_sent, record_skipped, ccid_labels=None):
                self.sent.append((username, ttype))
                self.payloads.append(payload)
                record_sent(uid, ttype)
                return True

        client = ThreeCopyClient()
        svc, tt = self._send_ready_svc(client)
        with mock.patch.object(client, "fetch_cloud_v2_inventory",
                               return_value=[{"uaid": "u-9", "ccid": "t-cc-1"}]):
            self.assertTrue(svc.send_trade(222, "bob", ["u-9"], "DownTest1", tt))
        self.assertEqual(client.payloads[0]["senderOffer"]
                         ["collectibleItemInstanceIds"], ["cc-1"])
        self.assertEqual([e["ccid"] for e in svc.user_ccids[50]],
                         ["cc-3", "cc-2"])

        with mock.patch.object(client, "fetch_cloud_v2_inventory",
                               return_value=[{"uaid": "u-10", "ccid": "t-cc-2"}]):
            self.assertTrue(svc.send_trade(333, "carl", ["u-10"], "DownTest1", tt))
        self.assertEqual(client.payloads[1]["senderOffer"]
                         ["collectibleItemInstanceIds"], ["cc-3"])
        self.assertEqual([e["ccid"] for e in svc.user_ccids[50]], ["cc-2"])

    def test_run_file_based_cap_counts_sent_and_skipped_rows(self):
        """sent_base counts all retained rows (2 sent + 2 skipped = cap of 4
        consumed), while the rolling 24h ledger stays a separate count."""
        _seed_group()
        sig = TradeBotService(FakeClient(), CFG,
                              log_fn=lambda m: None).generate_trade_types()[0]["sig"]
        state.save_sent_trades({
            "999": [{"f": sig, "g": "DownTest", "k": "sent", "t": 0.0},
                    {"f": sig, "g": "DownTest", "k": "skipped", "t": 0.0},
                    "DownTest1", "DownTest1:SKIPPED"]})
        cfg = {**CFG, "trading_limits": {**CFG["trading_limits"],
                                         "max_trades_from_file": True}}
        client = FakeClient()
        svc = TradeBotService(client, cfg, log_fn=lambda m: None)
        inv = lambda uid: [{"uaid": "u-9", "ccid": "t-cc-1"}]
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=OWNERS), \
             mock.patch.object(client, "fetch_cloud_v2_inventory", side_effect=inv):
            svc.run(max_trades_sent=3)
        self.assertEqual(client.sent, [])
        st = svc.status()
        self.assertEqual(st["history_sent"], 2)
        self.assertEqual(st["history_skipped"], 2)
        self.assertEqual(st["trades_24h"], 0)

    def test_stoppable_sleep_returns_early_when_stopped(self):
        # Regression: Stop was only checked between users, so configured
        # delays + rate-limit retries made the button appear dead.
        svc, _ = self._svc()
        svc._stop_event.set()
        t0 = time.time()
        svc._stoppable_sleep(30)
        self.assertLess(time.time() - t0, 1.0)

    def test_stoppable_sleep_sleeps_full_when_not_stopped(self):
        svc, _ = self._svc()
        t0 = time.time()
        svc._stoppable_sleep(0.6)
        self.assertGreaterEqual(time.time() - t0, 0.5)


class TestLedgerVisibility(_StableTmpTestCase):
    def test_status_splits_sent_skipped_and_reports_scope(self):
        """Retained history rows split sent/skipped (dict + legacy string);
        the rolling 24h log stays a separate quantity."""
        svc = TradeBotService(FakeClient(), CFG, log_fn=lambda m: None)
        svc.sent_trades = {"u1": [{"f": "a", "g": "G", "k": "sent", "t": 0.0},
                                  {"f": "b", "g": "G", "k": "skipped", "t": 0.0},
                                  "DownTest1", "DownTest1:SKIPPED"],
                           "u2": ["OtherG2"]}
        svc.your_user_id = 111
        st = svc.status()
        self.assertEqual(st["history_sent"], 3)
        self.assertEqual(st["history_skipped"], 2)
        self.assertEqual(st["trades_sent"], 0)
        self.assertEqual(st["trades_24h"], 0)
        self.assertEqual(st["cap_24h"], 100)
        self.assertEqual(st["data_root"], str(state.data_dir()))
        self.assertEqual(st["account_id"], 111)
        self.assertIn("unknown outcomes", st["cap_scope_warning"])

    def test_run_labels_history_ledger_not_all_sent(self):
        """The startup ledger line must not call skipped rows 'sent trades'."""
        _seed_group()
        sig = TradeBotService(FakeClient(), CFG,
                              log_fn=lambda m: None).generate_trade_types()[0]["sig"]
        state.save_sent_trades({
            "999": [{"f": sig, "g": "DownTest", "k": "sent", "t": 0.0},
                    {"f": sig, "g": "DownTest", "k": "skipped", "t": 0.0},
                    "DownTest1", "DownTest1:SKIPPED"]})
        logs = []
        client = FakeClient()
        svc = TradeBotService(client, CFG, log_fn=logs.append)
        inv = lambda uid: [{"uaid": "u-9", "ccid": "t-cc-1"}]
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=OWNERS), \
             mock.patch.object(client, "fetch_cloud_v2_inventory", side_effect=inv):
            svc.run(max_trades_sent=1)
        text = "\n".join(logs)
        self.assertIn("History ledger: 2 sent + 2 skipped = 4 retained rows "
                      "across 1 users", text)
        self.assertIn(f"data root {state.data_dir()}", text)
        self.assertIn("account 111", text)
        self.assertIn("exclude unknown outcomes", text)
        self.assertIn("Known 24h sends in this data root: 0/100", text)
        self.assertNotIn("previously sent trades", text)

    def test_history_counts_uses_snapshot_of_entry_lists(self):
        """A recipient dict gaining a key mid-count must not raise and must
        not count the newly added key."""
        svc = TradeBotService(FakeClient(), CFG, log_fn=lambda m: None)

        class MutatingList(list):
            def __iter__(self):
                svc.sent_trades["u2"] = [{"f": "b", "g": "G", "k": "sent",
                                          "t": 0.0}]
                return super().__iter__()

        svc.sent_trades = {"u1": MutatingList(
            [{"f": "a", "g": "G", "k": "sent", "t": 0.0}])}
        st = svc.status()
        self.assertEqual(st["history_sent"], 1)
        self.assertEqual(st["history_skipped"], 0)


class TestOwnersFetchAbort(unittest.TestCase):
    def test_fetch_bc_copies_data_logs_and_aborts(self):
        from core.roblox_api import RobloxClient
        client = object.__new__(RobloxClient)  # skip __init__/credential setup
        client.rolimons_session = mock.Mock()
        client.rolimons_session.get.side_effect = IOError("conn timeout")
        log = []
        n = {"i": 0}

        def abort():
            n["i"] += 1
            return n["i"] > 4  # abort a couple of attempts in

        with mock.patch("core.roblox_api.time.sleep"):
            with self.assertRaises(RuntimeError) as cm:
                client.fetch_bc_copies_data(
                    60, log_fn=log.append, should_abort=abort)
        self.assertIn("aborted", str(cm.exception))
        self.assertTrue(log)          # every failed attempt was reported
        self.assertIn("[owners] item 60: attempt", log[0])


class TestOwnersFetchTerminalErrors(unittest.TestCase):
    @staticmethod
    def _client():
        from core.roblox_api import RobloxClient
        client = object.__new__(RobloxClient)  # skip __init__/credential setup
        client.rolimons_session = mock.Mock()
        return client

    def test_404_fails_fast_with_uaid_diagnosis(self):
        client = self._client()
        resp = mock.Mock(status_code=404)
        client.rolimons_session.get.return_value = resp
        # details fetched earlier, and this id is not tracked on Rolimons
        client.rolimons_item_values = {"19827289": ["Sparkle Time Fedora"]}
        log = []
        with mock.patch("core.roblox_api.time.sleep") as sleep_mock:
            result = client.fetch_bc_copies_data(31281416357406, log_fn=log.append)
        self.assertEqual(result, [])
        self.assertEqual(client.rolimons_session.get.call_count, 1)  # no retry ladder
        sleep_mock.assert_not_called()
        joined = "\n".join(log)
        self.assertIn("NOT a Rolimons-tracked catalog item", joined)
        self.assertIn("UAID", joined)
        self.assertIn("fix/remove this row", joined)

    def test_known_id_404_message_differs(self):
        client = self._client()
        client.rolimons_session.get.return_value = mock.Mock(status_code=404)
        client.rolimons_item_values = {"60": ["Sparkle Time Fedora"]}
        log = []
        with mock.patch("core.roblox_api.time.sleep"):
            result = client.fetch_bc_copies_data(60, log_fn=log.append)
        self.assertEqual(result, [])
        self.assertIn("tracks item 60", log[0])

    def test_no_details_cache_gives_neutral_message(self):
        client = self._client()
        client.rolimons_session.get.return_value = mock.Mock(status_code=404)
        log = []
        with mock.patch("core.roblox_api.time.sleep"):
            result = client.fetch_bc_copies_data(12345678901234, log_fn=log.append)
        self.assertEqual(result, [])
        self.assertIn("HTTP 404", log[0])
        self.assertNotIn("UAID", log[0])

    def test_5xx_still_retries(self):
        client = self._client()
        client.rolimons_session.get.return_value = mock.Mock(status_code=503)
        log = []
        with self.assertRaises(RuntimeError):
            with mock.patch("core.roblox_api.time.sleep"):
                client.fetch_bc_copies_data(60, log_fn=log.append)
        self.assertEqual(client.rolimons_session.get.call_count, 20)


class Test2FAUserIdResolution(unittest.TestCase):
    def test_2fa_url_uses_get_user_id_not_missing_attr(self):
        import base64 as _b64, json as _json
        from core.roblox_api import RobloxClient
        client = object.__new__(RobloxClient)
        client.roblox_session = mock.MagicMock()
        client.roblox_cookie = "cookie"
        client.opt_secret = "JBSWY3DPEHPK3PXP"
        client.x_csrf_token = "csrf"
        client.rolimons_item_values = {}

        client.roblox_session.get.return_value = mock.Mock(
            status_code=200, json=lambda: {"id": 999})
        client.roblox_session.post.return_value = mock.Mock(
            status_code=403, headers={"x-csrf-token": "csrf2"})

        meta = _b64.b64encode(_json.dumps(
            {"challengeId": "cid-1", "actionType": "Generic"}).encode()).decode()
        original = mock.Mock(status_code=403)
        original.headers = {
            "rblx-challenge-type": "twostepverification",
            "rblx-challenge-id": "cid-1",
            "rblx-challenge-metadata": meta,
        }

        twostep_ok = mock.Mock(status_code=200)
        twostep_ok.json.return_value = {"verificationToken": "vt-1"}
        continue_ok = mock.Mock(status_code=200)
        trade_ok = mock.Mock(status_code=200)
        trade_ok.json.return_value = {"tradeId": "T1"}

        with mock.patch("core.roblox_api.requests.Session") as sess_cls, \
             mock.patch("core.roblox_api.time.sleep"):
            sess = sess_cls.return_value
            sess.post.side_effect = [twostep_ok, continue_ok, trade_ok]
            result = client.handle_2fa_challenge(original, {}, "targetuser")

        self.assertTrue(result)
        urls = [c.args[0] for c in sess.post.call_args_list]
        self.assertTrue(any("/users/999/challenges/authenticator/verify" in u for u in urls),
                        f"twostep URL must use own user id 999; got {urls}")


class TestTargetInventoryCache(unittest.TestCase):
    def test_one_fetch_per_user_across_trade_types(self):
        bot = object.__new__(TradeBotService)
        bot._target_inv_cache = {}
        calls = []

        class C:
            def fetch_cloud_v2_inventory(self, uid):
                calls.append(uid)
                return [{"uaid": f"a{uid}", "ccid": "c1"}]

        bot.client = C()
        first = bot._target_inventory(222)
        second = bot._target_inventory(222)      # same user, 2nd trade type
        other = bot._target_inventory(333)
        self.assertIs(second, first)
        self.assertEqual(calls, [222, 333])      # one fetch per user, not per type


class _FindBot(TradeBotService):
    """Hand-built stub for find_candidates tests - no network, no real state."""

    def __init__(self):
        self.client = mock.MagicMock()
        self.logs = []
        self.calls = []
        self._stop_event = threading.Event()
        self._cells_lock = threading.Lock()
        self._owners_hit_logged = set()
        self.owners_memory_cache = {}

    def print(self, msg):
        self.logs.append(str(msg))

    def _set_phase(self, phase, summary=""):
        pass

    def get_item_owners(self, *a, **k):
        self.calls.append(a[0] if a else None)
        return []


class TestTwoPhaseCandidateSearch(unittest.TestCase):
    def test_unique_fetch_once_and_new_log_lines(self):
        bot = _FindBot()
        tts = [
            {"type": "G1", "required_items": {"60": 1, "70": 1}},
            {"type": "G2", "required_items": {"70": 1}},
        ]
        cands = {"u1": {"username": "u", "uaids": [], "days_owned": 3}}
        with mock.patch.object(bot, "find_candidates_for_trade_type",
                               return_value=cands):
            out = bot.find_candidates(tts)
        self.assertEqual(bot.calls, ["60", "70"])   # deduped, order preserved (JSON string keys)
        self.assertEqual(out["G1"]["candidates"], cands)
        text = "\n".join(bot.logs)
        self.assertIn("Gathering owners for 2 unique item(s) across 2 trade group(s)", text)
        self.assertIn("Owner gathering complete - matching combinations", text)
        self.assertIn("Matching complete: 2/2 trade group(s)", text)
        self.assertNotIn("Finding candidates for trade type", text)
        self.assertNotRegex(text, r"Filtered \d+ users")
        self.assertNotRegex(text, r"Found \d+ users")

    def test_cache_hit_logged_once_with_name(self):
        bot = _FindBot()
        now = time.time()
        owners = [{"user_id": 1}]
        bot.owners_memory_cache[99] = (now - 300, owners)
        bot.client.rolimons_item_values = {"99": ["Darkheart", "DK", 10, 10]}
        first = bot._get_raw_item_owners(99)
        second = bot._get_raw_item_owners(99)
        self.assertIs(first, second)
        hits = [ln for ln in bot.logs if "Darkheart" in ln and "memory cache" in ln]
        self.assertEqual(len(hits), 1)               # once per item per run
        self.assertIn("(99)", hits[0])
        self.assertIn("age 5m", hits[0])


class TestFieldDataSurfacing(unittest.TestCase):
    def test_field_data_resolves_ccid_labels_with_code(self):
        resp = mock.Mock()
        resp.json.return_value = {"errors": [{
            "code": 6,
            "message": "One or more items in the trade are invalid",
            "fieldData": ["c1", " unknown-cc"],
        }]}
        parsed = RobloxClient._parse_trade_errors(
            resp, {"c1": "Darkheart (your offer)"})
        self.assertTrue(parsed.endswith("[code 6, invalid instances: "
                                        "Darkheart (your offer), unknown-cc]"))
        self.assertTrue(parsed.startswith("One or more items"))

    def test_no_field_data_shows_code(self):
        resp = mock.Mock()
        resp.json.return_value = {"errors": [{"code": 6, "message": "boom"}]}
        self.assertEqual(RobloxClient._parse_trade_errors(resp), "boom [code 6]")


class TestQueueDupQuantities(unittest.TestCase):
    def test_duplicate_combo_ids_become_quantities(self):
        from webui.server import _queue_to_groups
        groups = _queue_to_groups([
            {"group_name": "d", "path": "downgrade",
             "payload": {"anchor_asset_id": 9, "item_ids": [101, 101]}},
            {"group_name": "u", "path": "upgrade",
             "payload": {"give_ids": [5, 5], "get_id": 7}},
            {"group_name": "c", "path": "custom",
             "payload": {"offer": {"5": 1}, "require": [303, 303], "offer_robux": 0}},
        ])
        gs = {g["name"]: g for g in groups}
        self.assertEqual(gs["d"]["offer"], {"9": 1})
        self.assertEqual(gs["d"]["require"], {"101": 2})
        self.assertEqual(gs["u"]["offer"], {"5": 2})
        self.assertEqual(gs["u"]["require"], {"7": 1})
        self.assertEqual(gs["c"]["offer"], {"5": 1})
        self.assertEqual(gs["c"]["require"], {"303": 2})


class TestDescribeTrade(unittest.TestCase):
    def test_describe_trade_names_qty_values_spread(self):
        from types import SimpleNamespace
        bot = object.__new__(TradeBotService)
        bot.client = SimpleNamespace(rolimons_item_values={
            "10": ["Darkheart", "DK", 100, -1],
            "20": ["Ball", "BL", 0, 50000],
        })
        s = bot._describe_trade({"10": {"qty": 1}}, {"20": 2})
        self.assertIn("Darkheart x1", s)
        self.assertIn("Ball x2", s)
        self.assertIn("50k", s)
        self.assertIn("+", s)

    def test_describe_trade_overpay_is_direction_aware(self):
        # upgrade: give 100 for get 100k -> bot pays extra -> -99.9% overpay
        from types import SimpleNamespace
        bot = object.__new__(TradeBotService)
        bot.client = SimpleNamespace(rolimons_item_values={
            "10": ["Darkheart", "DK", 100, -1],
            "20": ["Ball", "BL", 0, 50000],
        })
        up = bot._describe_trade({"10": {"qty": 1}}, {"20": 2}, direction="up")
        self.assertIn("overpay", up)
        self.assertIn("-", up)
        down = bot._describe_trade({"10": {"qty": 1}}, {"20": 2})
        self.assertIn("overpay", down)
        self.assertIn("+", down)


if __name__ == "__main__":
    unittest.main()
