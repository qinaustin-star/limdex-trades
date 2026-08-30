"""Tests for features 2a/2b/3: ccid parking, Auto startup delay (hold wait +
24h-cap simulation), warning popups, trade_log.json, run report."""
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

from core import state
from core.roblox_api import RobloxClient
from executor.trade_bot import TradeBotService
from tests.test_trade_bot import CFG, FakeClient, OWNERS, _StableTmpTestCase, _seed_group

CFG_AUTO = {**CFG, "delays": {**CFG["delays"], "start_time_delay_minutes": "Auto"}}


def _iso_ago(seconds):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()


class TestStartDelayParsing(unittest.TestCase):
    def test_auto_vs_numeric(self):
        bot = object.__new__(TradeBotService)
        bot.start_time_delay_minutes = "Auto"
        self.assertTrue(bot._start_delay_auto())
        bot.start_time_delay_minutes = " AUTO "
        self.assertTrue(bot._start_delay_auto())
        bot.start_time_delay_minutes = 5
        self.assertFalse(bot._start_delay_auto())
        bot.start_time_delay_minutes = 0
        self.assertFalse(bot._start_delay_auto())


class TestParkCopies(_StableTmpTestCase):
    def _svc(self):
        client = FakeClient()
        return TradeBotService(client, CFG, log_fn=lambda m: None), client

    def test_hold_and_invalid_park_only_own_ccids(self):
        svc, _ = self._svc()
        svc.fetch_own_inventory()  # owns cc-1 (free) + cc-2 (held)
        svc.park_copies(["cc-1", "partner-cc"], "items invalid [code 6]")
        self.assertIn("cc-1", svc.ccid_on_hold_blacklist)
        self.assertIn("cc-1", state.session_hard_ccids)
        self.assertNotIn("partner-cc", svc.ccid_on_hold_blacklist)
        self.addCleanup(state.clear_session_exclusions)

        svc.park_copies(["cc-2"], "ON_HOLD")
        self.assertIn("cc-2", svc.ccid_on_hold_blacklist)
        self.assertNotIn("cc-2", state.session_hard_ccids)  # hold != hard exclude

    def test_pick_avoids_parked_ccids(self):
        svc, _ = self._svc()
        svc.fetch_own_inventory()
        svc.park_copies(["cc-1"], "invalid")
        self.addCleanup(state.clear_session_exclusions)
        self.assertIsNone(svc._pick_ccids(50, 1))  # cc-1 parked, cc-2 held

    def test_maybe_park_callback(self):
        client = object.__new__(RobloxClient)
        client.log_fn = lambda m: None
        calls = []
        client.park_cb = lambda ccids, reason: calls.append((ccids, reason))

        def resp(body):
            return SimpleNamespace(status_code=400, text="", headers={},
                                   json=lambda: body)

        client._maybe_park(resp({"errors": [{"code": 24, "message": "items are on hold",
                                             "fieldData": ["cc-1", " partner-cc"]}]}), "ON_HOLD")
        self.assertEqual(calls, [(["cc-1", "partner-cc"], "ON_HOLD")])
        calls.clear()
        client._maybe_park(resp({"errors": [{"code": 22, "message": "privacy"}]}), "PRIVACY")
        client._maybe_park(resp({"errors": [{"code": 14, "message": "too many"}]}), "TRADE_LIMIT")
        client._maybe_park(resp({"errors": [{"code": 6, "message": "x"}]}), None)
        self.assertEqual(calls, [])


class TestHoldWait(_StableTmpTestCase):
    def _svc(self, collectibles):
        client = FakeClient()
        client.fetch_own_collectibles = lambda uid: collectibles
        svc = TradeBotService(client, CFG, log_fn=lambda m: None)
        svc.your_user_id = 111
        return svc

    def test_furthest_held_copy_governs_with_grace(self):
        svc = self._svc([
            {"assetId": 50, "isOnHold": True, "updated": _iso_ago(1 * 3600)},   # 47h left
            {"assetId": 50, "isOnHold": True, "updated": _iso_ago(40 * 3600)},  # 8h left
            {"assetId": 99, "isOnHold": True, "updated": _iso_ago(1 * 3600)},   # not offered
            {"assetId": 50, "isOnHold": False, "updated": _iso_ago(0)},
        ])
        wait = svc._predict_hold_wait({50})
        # clear = received(1h ago) + 48h + 5min grace -> the copy that clears LAST
        self.assertAlmostEqual(wait, 47 * 3600 + 300, delta=15)

    def test_nothing_relevant_held_is_zero(self):
        svc = self._svc([
            {"assetId": 50, "isOnHold": False, "updated": _iso_ago(10)},
            {"assetId": 99, "isOnHold": True, "updated": _iso_ago(10)},
        ])
        self.assertEqual(svc._predict_hold_wait({50}), 0.0)

    def test_missing_isonhold_field_skips_wait(self):
        svc = self._svc([{"assetId": 50, "updated": _iso_ago(10)}])
        self.assertIsNone(svc._predict_hold_wait({50}))

    def test_received_time_handles_iso_and_epoch(self):
        now = time.time()
        self.assertAlmostEqual(TradeBotService._received_time(
            {"updated": now - 60}), now - 60, delta=2)
        self.assertAlmostEqual(TradeBotService._received_time(
            {"updated": _iso_ago(60)}), now - 60, delta=5)
        self.assertAlmostEqual(TradeBotService._received_time({}), now, delta=2)

    def test_still_held_check_uses_tradable_items(self):
        client = FakeClient()
        svc = TradeBotService(client, CFG, log_fn=lambda m: None)
        svc.your_user_id = 111
        held = svc._held_offer_assets({50})
        self.assertEqual(held, {50})  # FakeClient yields cc-2 on hold for asset 50


class TestCapWait(_StableTmpTestCase):
    def _svc(self):
        client = FakeClient()
        return TradeBotService(client, CFG, log_fn=lambda m: None)

    def _cells(self, n, user="1"):
        return [{"user_id": user, "trades": [{"name": f"g{i}"} for i in range(n)]}]

    def test_empty_log_needs_no_wait(self):
        svc = self._svc()
        with mock.patch.object(svc, "_cells_lock", threading.Lock()):
            svc._cells = self._cells(5)
            self.assertEqual(svc._calc_cap_wait(5, time.time()), 0.0)

    def test_full_log_pushes_second_send_a_day(self):
        svc = self._svc()
        now = time.time()
        for _ in range(99):
            state.append_trade_log({"time": now - 100, "user": "x", "group": "g"})
        with mock.patch.object(svc, "_cells_lock", threading.Lock()):
            svc._cells = self._cells(3)
            self.assertEqual(svc._calc_cap_wait(1, now), 0.0)   # 99 log + 1 own = 100 exactly
            wait = svc._calc_cap_wait(3, now)                    # 2nd send would hit 101
        # need = (now-100) + 1 + 86400 - (now + 1s offset)
        self.assertAlmostEqual(wait, 86300, delta=5)

    def test_planned_over_cap_is_clamped(self):
        svc = self._svc()
        with mock.patch.object(svc, "_cells_lock", threading.Lock()):
            svc._cells = self._cells(150)
            svc._calc_cap_wait(150, time.time())  # must not raise


class TestTradeLog(_StableTmpTestCase):
    def test_read_time_prune_drops_only_stale(self):
        now = time.time()
        state.append_trade_log({"time": now - 25 * 3600, "user": "a", "group": "old"})
        state.append_trade_log({"time": now - 60, "user": "b", "group": "new"})
        entries = state.load_trade_log()
        self.assertEqual([e["group"] for e in entries], ["new"])
        # file itself was rewritten without the stale entry
        import json, os
        with open(state.store_path("trade_log.json")) as fh:
            on_disk = [e["group"] for e in json.load(fh)["entries"]]
        self.assertEqual(on_disk, ["new"])

    def test_record_sent_appends_via_run(self):
        _seed_group()
        client = FakeClient()
        svc = TradeBotService(client, CFG, log_fn=lambda m: None)
        inv = lambda uid: [{"uaid": "u-9", "ccid": "t-cc-1"}]
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=OWNERS), \
             mock.patch.object(client, "fetch_cloud_v2_inventory", side_effect=inv):
            svc.run(max_trades_sent=1)
        entries = state.load_trade_log()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["user"], "222")
        self.assertEqual(entries[0]["group"], "DownTest")


class TestRunReport(_StableTmpTestCase):
    def test_aggregates_per_group(self):
        svc = TradeBotService(FakeClient(), CFG, log_fn=lambda m: None)
        svc._cells = [
            {"user_id": "1", "trades": [{"name": "A", "status": "sent"},
                                        {"name": "B", "status": "failed"}]},
            {"user_id": "2", "trades": [{"name": "A", "status": "skipped"},
                                        {"name": "A", "status": "queued"}]},
        ]
        svc._set_phase("done", "Done")
        snap = svc.jobs_snapshot()
        self.assertEqual(snap["report"], [
            {"group": "A", "sent": 1, "failed": 0, "skipped": 1},
            {"group": "B", "sent": 0, "failed": 1, "skipped": 0},
        ])


class TestWarningModal(_StableTmpTestCase):
    def _svc(self, **overrides):
        cfg = {**CFG_AUTO, "delays": {**CFG_AUTO["delays"], **overrides}}
        return TradeBotService(FakeClient(), cfg, log_fn=lambda m: None)

    def test_snapshot_carries_modal_then_clears(self):
        svc = self._svc()
        svc._open_modal("startup", hold_wait_min=600)
        snap = svc.jobs_snapshot()
        self.assertEqual(snap["modal"]["hold_wait_min"], 600)
        self.assertTrue(snap["modal"]["can_wait"])
        self.assertTrue(svc.resolve_modal("proceed"))
        self.assertIsNone(svc.jobs_snapshot().get("modal"))

    def test_resolve_with_no_modal_is_false(self):
        svc = self._svc()
        self.assertFalse(svc.resolve_modal("proceed"))

    def test_await_returns_answer_and_stop_cancels(self):
        svc = self._svc()
        svc._open_modal("still_held")
        svc.resolve_modal("cancel")
        self.assertEqual(svc._await_modal_answer(), "cancel")
        svc._stop_event.set()
        svc._open_modal("still_held")
        self.assertEqual(svc._await_modal_answer(), "cancel")
        self.addCleanup(svc._stop_event.clear)

    def test_disabled_warnings_never_open_modal(self):
        svc = self._svc(disable_startup_warnings=True)
        svc._open_modal("startup", hold_wait_min=600)
        self.assertFalse(svc._modal_open())

    def test_no_clobber_of_unanswered_modal(self):
        svc = self._svc()
        svc._open_modal("startup", hold_wait_min=600)
        svc._open_modal("still_held")
        snap = svc.jobs_snapshot()
        self.assertEqual(snap["modal"]["kind"], "startup")


class TestStillHeldFlow(_StableTmpTestCase):
    def _svc(self, **overrides):
        cfg = {**CFG_AUTO, "delays": {**CFG_AUTO["delays"], **overrides}}
        return TradeBotService(FakeClient(), cfg, log_fn=lambda m: None)

    def test_poll_off_modal_has_only_proceed_cancel(self):
        svc = self._svc(poll_hold_status=False)
        with mock.patch.object(svc, "_held_offer_assets", return_value={50}), \
             mock.patch.object(svc, "_await_modal_answer", return_value="proceed"):
            self.assertEqual(svc._resolve_still_held({50}), "proceed")
        self.assertTrue(svc._modal_open())  # modal path was taken
        self.assertFalse(svc.jobs_snapshot()["modal"]["can_wait"])
        svc.resolve_modal("cancel")

    def test_wait_it_out_rechecks_every_5min_until_clear(self):
        svc = self._svc()
        seq = iter([{50}, {50}, set()])
        with mock.patch.object(svc, "_held_offer_assets", side_effect=lambda i: next(seq)), \
             mock.patch.object(svc, "_stoppable_sleep") as slept, \
             mock.patch.object(svc, "_await_modal_answer", side_effect=["wait", "wait"]):
            self.assertEqual(svc._resolve_still_held({50}), "proceed")
        slept.assert_has_calls([mock.call(300), mock.call(300)])
        svc.resolve_modal("cancel")

    def test_disabled_poll_on_awaits_silently(self):
        svc = self._svc(disable_startup_warnings=True)
        seq = iter([{50}, set()])
        with mock.patch.object(svc, "_held_offer_assets", side_effect=lambda i: next(seq)), \
             mock.patch.object(svc, "_stoppable_sleep") as slept:
            self.assertEqual(svc._resolve_still_held({50}), "proceed")
        slept.assert_called_once_with(300)
        self.assertFalse(svc._modal_open())

    def test_disabled_poll_off_proceeds_without_check_loop(self):
        svc = self._svc(disable_startup_warnings=True, poll_hold_status=False)
        with mock.patch.object(svc, "_held_offer_assets", return_value={50}) as held, \
             mock.patch.object(svc, "_stoppable_sleep") as slept:
            self.assertEqual(svc._resolve_still_held({50}), "proceed")
        held.assert_called_once()  # single check, no loop
        slept.assert_not_called()


class TestRunAutoFlow(_StableTmpTestCase):
    def _svc(self):
        client = FakeClient()
        return TradeBotService(client, CFG_AUTO, log_fn=lambda m: None), client

    def test_auto_run_completes_without_waits(self):
        _seed_group()
        svc, client = self._svc()
        inv = lambda uid: [{"uaid": "u-9", "ccid": "t-cc-1"}]
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=OWNERS), \
             mock.patch.object(client, "fetch_cloud_v2_inventory", side_effect=inv), \
             mock.patch.object(client, "fetch_own_collectibles", return_value=[]) as coll, \
             mock.patch.object(svc, "_sleep_with_progress") as slept:
            svc.run(max_trades_sent=1)
        coll.assert_called_once_with(111)
        slept.assert_not_called()
        self.assertEqual(len(client.sent), 1)

    def test_dry_run_skips_auto_entirely(self):
        _seed_group()
        svc, client = self._svc()
        with mock.patch.object(svc, "_get_raw_item_owners", return_value=OWNERS), \
             mock.patch.object(client, "fetch_own_collectibles") as coll:
            svc.run(dry_run=True)
        coll.assert_not_called()
        self.assertEqual(client.sent, [])

    def test_cancel_at_startup_warning_sends_nothing(self):
        _seed_group()
        svc, client = self._svc()
        with mock.patch.object(svc, "_predict_hold_wait", return_value=1000 * 60.0), \
             mock.patch.object(svc, "_get_raw_item_owners", return_value=OWNERS):
            t = threading.Thread(target=svc.run, daemon=True)
            t.start()
            deadline = time.time() + 5
            while not svc._modal_open() and time.time() < deadline:
                time.sleep(0.02)
            self.assertTrue(svc._modal_open())
            svc.resolve_modal("cancel")
            t.join(timeout=5)
        self.assertFalse(t.is_alive())
        self.assertEqual(client.sent, [])
        self.assertEqual(svc.status()["phase"], "done")

    def test_progress_wait_answered_proceed_sends(self):
        _seed_group()
        svc, client = self._svc()
        inv = lambda uid: [{"uaid": "u-9", "ccid": "t-cc-1"}]
        with mock.patch.object(svc, "_predict_hold_wait", return_value=1000 * 60.0), \
             mock.patch.object(svc, "_get_raw_item_owners", return_value=OWNERS), \
             mock.patch.object(client, "fetch_cloud_v2_inventory", side_effect=inv), \
             mock.patch.object(svc, "_sleep_with_progress") as slept:
            t = threading.Thread(target=svc.run, daemon=True)
            t.start()
            deadline = time.time() + 5
            while not svc._modal_open() and time.time() < deadline:
                time.sleep(0.02)
            svc.resolve_modal("proceed")
            t.join(timeout=5)
        self.assertFalse(t.is_alive())
        slept.assert_not_called()
        self.assertEqual(len(client.sent), 1)


if __name__ == "__main__":
    unittest.main()
