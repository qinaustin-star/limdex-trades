"""Preparation pauses the real pipeline before sending and resumes the same candidates."""
from copy import deepcopy
import threading
import time
from pathlib import Path
from unittest import mock

from core import state
from executor.trade_bot import TradeBotService
from tests.test_trade_bot import _StableTmpTestCase, FakeClient, CFG, OWNERS, _seed_group


class PreparedRunTests(_StableTmpTestCase):
    def setUp(self):
        super().setUp()
        state.clear_session_exclusions();self.addCleanup(state.clear_session_exclusions)
        _seed_group()
        self.client=FakeClient()
        self.bot=TradeBotService(self.client,deepcopy(CFG),log_fn=lambda message:None)
        self.owners=mock.patch.object(self.bot,'_get_raw_item_owners',return_value=OWNERS).start()
        self.target=mock.patch.object(self.client,'fetch_cloud_v2_inventory',return_value=[{'uaid':'u-9','ccid':'target-cc'}]).start()
        self.webhook=mock.patch.object(self.bot,'live_webhook').start()
        mock.patch.object(self.bot,'_avatar_prefetch').start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(self.cleanup_worker)

    def cleanup_worker(self):
        self.bot.stop()
        if self.bot._thread:self.bot._thread.join(timeout=3)

    def wait_ready(self):
        deadline=time.time()+3
        while time.time()<deadline:
            status=self.bot.status()
            if status.get('awaiting_review'):return status
            if not status['running']:self.fail(str(status))
            time.sleep(.005)
        self.fail('Preparation never reached review')

    def test_zero_sends_before_start_and_no_second_owner_search(self):
        self.bot.start(wait_for_review=True)
        status=self.wait_ready();lookups=self.owners.call_count
        self.assertEqual(status['phase'],'prepared')
        self.assertEqual(self.client.sent,[])
        self.assertEqual(state.load_trade_log(),[])
        self.assertTrue(self.bot.last_user_priority)
        self.assertTrue(self.bot.jobs_snapshot()['cells'])
        self.webhook.assert_not_called()
        self.bot.resume_prepared();self.bot._thread.join(timeout=3)
        self.assertFalse(self.bot.status()['running'])
        self.assertEqual(len(self.client.sent),1)
        self.assertEqual(self.owners.call_count,lookups)
        self.assertFalse(self.bot.status()['awaiting_review'])

    def test_fixed_delay_starts_at_approval_even_after_long_idle_and_review(self):
        self.bot.cfg['delays']['start_time_delay_minutes'] = 2
        clock = [30000.0]
        with mock.patch('executor.trade_bot.time.monotonic', side_effect=lambda: clock[0]), \
             mock.patch.object(self.bot, '_sleep_with_progress') as sleep:
            self.bot.start(wait_for_review=True)
            self.wait_ready()
            clock[0] += 500
            self.assertEqual(self.bot.status()['startup_remaining'], 0)
            self.bot.resume_prepared()
            self.bot._thread.join(3)
        sleep.assert_called_once_with(120, 'Waiting before sending trades')
        self.assertEqual(len(self.client.sent), 1)

    def test_early_start_uses_matching_worker_and_only_remaining_delay(self):
        from webui import server
        self.bot.cfg['delays']['start_time_delay_minutes'] = 2
        clock = [1000.0]
        entered, release = threading.Event(), threading.Event()
        def blocked(*args):
            entered.set()
            release.wait(3)
            return OWNERS
        self.owners.side_effect = blocked
        with mock.patch('executor.trade_bot.time.monotonic', side_effect=lambda: clock[0]), \
             mock.patch.object(self.bot, '_sleep_with_progress') as sleep, \
             mock.patch.object(server, '_build_context', return_value={'bot': self.bot}):
            http = server.create_app().test_client()
            self.bot.start(wait_for_review=True)
            worker = self.bot._thread
            try:
                self.assertTrue(entered.wait(2))
                status = self.bot.status()
                self.assertTrue(status['can_start'])
                approval = {'preparation_id': status['preparation_id']}
                def start(body):
                    return http.post('/api/send/start', json=body).status_code
                for bad in ({}, {'preparation_id': None}, {'preparation_id': 'old'},
                            dict(approval, dry_run=True), dict(approval, max_trades_sent=5)):
                    self.assertEqual(start(bad), 409)
                clock[0] += 900
                self.assertEqual(start(approval), 200)
                clock[0] += 35
                self.assertEqual(self.bot.status()['startup_remaining'], 85)
                self.assertFalse(self.bot.status()['can_start'])
                self.assertEqual(start(approval), 409)
                self.assertEqual(self.client.sent, [])
            finally:
                release.set()
                worker.join(3)
            self.assertEqual(start(approval), 409)
        self.assertIs(self.bot._thread, worker)
        self.assertEqual(self.owners.call_count, 1)
        sleep.assert_called_once_with(85, 'Waiting before sending trades')
        self.assertEqual(len(self.client.sent), 1)

    def test_auto_hold_lookup_overlaps_matching_and_cap_uses_final_count(self):
        self.bot.cfg['delays'].update(start_time_delay_minutes='Auto', disable_startup_warnings=True)
        started, matching = threading.Event(), threading.Event()
        def estimate(_):
            started.set()
            self.assertTrue(matching.wait(2))
            return 60
        def owners(*args):
            matching.set()
            self.assertTrue(started.wait(2))
            return OWNERS
        self.owners.side_effect = owners
        with mock.patch.object(self.bot, '_predict_hold_wait', side_effect=estimate), \
             mock.patch.object(self.bot, '_calc_cap_wait', return_value=120) as cap, \
             mock.patch.object(self.bot, '_sleep_with_progress') as sleep:
            self.bot.start(wait_for_review=True)
            self.wait_ready()
            cap.assert_not_called()
            self.bot.resume_prepared()
            self.bot._thread.join(3)
        self.assertEqual(cap.call_args.args[0], 1)
        self.assertAlmostEqual(sum(call.args[0] for call in sleep.call_args_list), 120)
        self.assertEqual(len(self.client.sent), 1)

    def test_guard_failure_after_early_approval_clears_matches_without_notifying(self):
        entered, release = threading.Event(), threading.Event()
        def setup():
            entered.set()
            release.wait(3)
        valid = [True]
        self.bot.start(prepare=setup, wait_for_review=True, prepared_guard=lambda: valid[0])
        try:
            self.assertTrue(entered.wait(2))
            self.bot.resume_prepared()
            valid[0] = False
        finally:
            release.set()
            self.bot._thread.join(3)
        status = self.bot.status()
        self.assertIn('Prepare again', status['last_error'])
        self.assertFalse(status['users_preview_ready'])
        self.assertEqual(status['partial_count'], 0)
        self.assertEqual(self.client.sent, [])
        self.webhook.assert_not_called()

    def test_direct_delay_includes_provider_setup_and_stop_never_sends(self):
        self.bot.cfg['delays']['start_time_delay_minutes'] = 1
        clock = [456.0]
        entered, fetching = threading.Event(), threading.Event()
        def pricing():
            entered.set()
            self.assertTrue(fetching.wait(2))
            clock[0] += 45
        def inventory():
            fetching.set()
            self.assertTrue(entered.wait(2))
        with mock.patch('executor.trade_bot.time.monotonic', side_effect=lambda: clock[0]), \
             mock.patch.object(self.bot, 'fetch_own_inventory', side_effect=inventory), \
             mock.patch.object(self.bot, '_sleep_with_progress', side_effect=lambda *args: self.bot.stop()) as sleep:
            self.bot.start(prepare=pricing)
            self.bot._thread.join(3)
        sleep.assert_called_once_with(15, 'Waiting before sending trades')
        self.assertEqual(self.client.sent, [])

    def test_prepared_inputs_checked_again_after_startup_wait(self):
        self.bot.cfg['delays']['start_time_delay_minutes'] = 1
        valid = [True]
        def changed(*args):
            valid[0] = False
        with mock.patch.object(self.bot, '_sleep_with_progress', side_effect=changed):
            self.bot.start(wait_for_review=True, prepared_guard=lambda: valid[0])
            self.wait_ready()
            self.bot.resume_prepared()
            self.bot._thread.join(3)
        self.assertEqual(self.client.sent, [])
        self.assertIn('Prepare again', self.bot.status()['last_error'])

    def test_preparation_reports_real_owner_and_matching_counts(self):
        observations=[]
        original=self.bot._set_preparation
        def observe(*args,**kwargs):
            original(*args,**kwargs)
            observations.append(self.bot.jobs_snapshot()['preparation'])
        with mock.patch.object(self.bot,'_set_preparation',side_effect=observe):
            self.bot.start(wait_for_review=True);self.wait_ready()
        owners=[row for row in observations if row['stage']=='owners']
        matching=[row for row in observations if row['stage']=='matching']
        self.assertTrue(owners);self.assertTrue(matching)
        self.assertEqual(owners[0]['completed'],0)
        self.assertEqual(owners[-1]['completed'],owners[-1]['total'])
        self.assertTrue(owners[0]['item_name'])
        self.assertEqual(matching[-1]['completed'],matching[-1]['total'])
        self.assertEqual(self.bot.status()['preparation']['stage'],'ready')
        self.assertEqual(self.client.sent,[])

    def test_stop_cannot_release_the_gate_and_next_prepare_clears_old_approval(self):
        self.bot.start(wait_for_review=True);self.wait_ready()
        self.bot.cancel_preparation()
        self.assertEqual(self.client.sent,[])
        with self.assertRaises(RuntimeError):self.bot.resume_prepared()
        self.bot.start(wait_for_review=True);self.wait_ready()
        self.assertFalse(self.bot._review_event.is_set())
        self.assertEqual(self.client.sent,[])

    def test_changed_inputs_reject_start_without_releasing_worker(self):
        unchanged=[True]
        self.bot.start(wait_for_review=True,prepared_guard=lambda:unchanged[0]);self.wait_ready()
        unchanged[0]=False
        with self.assertRaisesRegex(RuntimeError,'Prepare again'):self.bot.resume_prepared()
        self.assertTrue(self.bot.status()['awaiting_review'])
        self.assertFalse(self.bot._review_event.is_set())
        self.assertEqual(self.client.sent,[])

    def test_second_start_or_second_resume_cannot_create_another_send(self):
        self.bot.start(wait_for_review=True);self.wait_ready()
        with self.assertRaises(RuntimeError):self.bot.start()
        self.bot.resume_prepared()
        with self.assertRaises(RuntimeError):self.bot.resume_prepared()
        self.bot._thread.join(timeout=3)
        self.assertEqual(len(self.client.sent),1)

    def test_no_matches_and_setup_failure_never_enter_review_or_send(self):
        self.owners.return_value=[]
        self.bot.start(wait_for_review=True);self.bot._thread.join(timeout=3)
        self.assertFalse(self.bot.status()['running'])
        self.assertFalse(self.bot.status()['awaiting_review'])
        self.assertIn('No matching recipients',self.bot.status()['summary'])
        self.assertEqual(self.client.sent,[])
        def fail():raise RuntimeError('fixture setup failed')
        self.bot.start(wait_for_review=True,prepare=fail);self.bot._thread.join(timeout=3)
        self.assertFalse(self.bot.status()['preparing'])
        self.assertIn('fixture setup failed',self.bot.status()['last_error'])
        self.assertEqual(self.client.sent,[])
        self.webhook.assert_not_called()

    def test_stop_while_searching_does_not_later_send(self):
        entered=threading.Event();release=threading.Event()
        def find(types):
            entered.set();release.wait(timeout=2);return {}
        with mock.patch.object(self.bot,'find_candidates',side_effect=find):
            self.bot.start(wait_for_review=True)
            self.assertTrue(entered.wait(timeout=2));self.bot.stop();release.set()
            self.bot._thread.join(timeout=3)
        self.assertFalse(self.bot.status()['running'])
        self.assertFalse(self.bot.status()['awaiting_review'])
        self.assertEqual(self.client.sent,[])

    def test_history_is_checked_again_after_review(self):
        self.bot.start(wait_for_review=True);self.wait_ready()
        state.save_sent_trades({'222':['DownTest1']})
        self.bot.resume_prepared();self.bot._thread.join(timeout=3)
        self.assertEqual(self.client.sent,[])

    def clear_history_http(self):
        from webui import server as srv
        with mock.patch.object(srv, '_build_context', return_value={'bot': self.bot}):
            return srv.create_app().test_client().post('/api/sent-trades/clear')

    def test_clear_history_while_idle_preserves_daily_send_log(self):
        state.save_sent_trades({'222': ['DownTest1']})
        state.append_trade_log({'time': time.time(), 'user': '222', 'group': 'DownTest'})
        daily_log = state.load_trade_log()
        response = self.clear_history_http()
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(state.load_sent_trades(), {})
        self.assertEqual(state.load_trade_log(), daily_log)

    def test_clear_prepared_history_preserves_matches_and_recalculates_file_cap(self):
        state.save_sent_trades({'222': ['DownTest1']})
        self.bot.cfg['trading_limits'].update(max_trades_from_file=True, max_trades_sent=1)
        self.bot.start(wait_for_review=True); self.wait_ready()
        worker = self.bot._thread
        recipients = deepcopy(self.bot.last_user_priority)
        lookups = self.owners.call_count
        self.assertEqual(self.bot.status()['history_sent'], 1)
        response = self.clear_history_http()
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(state.load_sent_trades(), {})
        self.assertEqual(self.bot.status()['history_sent'], 0)
        self.assertTrue(self.bot.status()['awaiting_review'])
        self.assertEqual(self.bot.last_user_priority, recipients)
        self.assertEqual(self.client.sent, [])
        self.bot.resume_prepared(); worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertIs(self.bot._thread, worker)
        self.assertEqual(self.owners.call_count, lookups)
        self.assertEqual(len(self.client.sent), 1)
        self.assertEqual(len(state.load_sent_trades()['222']), 1)

    def test_clear_history_is_rejected_during_active_preparation_and_sending(self):
        entered = threading.Event(); release = threading.Event()
        history = {'222': ['DownTest1']}; state.save_sent_trades(history)
        def pause(*args, **kwargs):
            entered.set(); release.wait(timeout=3)
        with mock.patch.object(self.bot, 'find_candidates', side_effect=pause):
            self.bot.start(wait_for_review=True)
            try:
                self.assertTrue(entered.wait(timeout=2))
                self.assertEqual(self.clear_history_http().status_code, 409)
                self.assertEqual(state.load_sent_trades(), history)
            finally:
                self.bot.stop(); release.set(); self.bot._thread.join(timeout=3)
        entered.clear(); release.clear()
        with mock.patch.object(self.client, 'execute_trade_send', side_effect=pause):
            # Use another recipient's history so the send reaches the client.
            history = {'999': ['DownTest1']}; state.save_sent_trades(history)
            self.bot.start(wait_for_review=True); self.wait_ready(); self.bot.resume_prepared()
            try:
                self.assertTrue(entered.wait(timeout=2))
                self.assertEqual(self.clear_history_http().status_code, 409)
                self.assertEqual(state.load_sent_trades(), history)
            finally:
                self.bot.stop(); release.set(); self.bot._thread.join(timeout=3)

    def test_clear_history_save_failure_keeps_prepared_history_and_returns_error(self):
        history = {'222': ['DownTest1']}; state.save_sent_trades(history)
        self.bot.start(wait_for_review=True); self.wait_ready()
        for failure in (False, OSError('private storage details')):
            with self.subTest(failure=type(failure).__name__):
                kwargs = {'side_effect': failure} if isinstance(failure, OSError) else {'return_value': failure}
                with mock.patch.object(state, 'save_sent_trades', **kwargs):
                    response = self.clear_history_http()
                self.assertEqual(response.status_code, 500)
                self.assertNotIn('private', response.get_json()['error'])
                self.assertEqual(state.load_sent_trades(), history)
                self.assertEqual(self.bot.sent_trades, history)
                self.assertTrue(self.bot.status()['awaiting_review'])

    def test_start_waits_for_history_clear_to_finish(self):
        state.save_sent_trades({'222': ['DownTest1']})
        self.bot.start(wait_for_review=True); self.wait_ready()
        attempted = threading.Event(); errors = []
        class ObservedLock:
            def __init__(self): self.lock = threading.Lock()
            def __enter__(self):
                if threading.current_thread().name == 'resume-history-check': attempted.set()
                self.lock.acquire()
            def __exit__(self, *args): self.lock.release()
        def resume():
            try: self.bot.resume_prepared()
            except Exception as exc: errors.append(exc)
        starter = threading.Thread(target=resume, name='resume-history-check')
        save = state.save_sent_trades
        def slow_save(history):
            if threading.current_thread() is threading.main_thread():
                starter.start()
                self.assertTrue(attempted.wait(timeout=2))
                self.assertFalse(self.bot._review_event.is_set())
            return save(history)
        with mock.patch.object(self.bot, '_start_lock', ObservedLock()), \
             mock.patch.object(state, 'save_sent_trades', side_effect=slow_save):
            self.bot.clear_sent_history()
            starter.join(timeout=3); self.bot._thread.join(timeout=3)
        self.assertFalse(starter.is_alive())
        self.assertFalse(self.bot._thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(self.client.sent), 1)

    def test_cancelled_preparation_does_not_prune_saved_history(self):
        history={'444':['OldRecipe99']};state.save_sent_trades(history)
        self.bot.start(wait_for_review=True);self.wait_ready()
        self.assertEqual(state.load_sent_trades(),history)
        self.bot.cancel_preparation()
        self.assertEqual(state.load_sent_trades(),history)
        self.assertEqual(self.client.sent,[])

    def test_hold_wait_is_preserved_and_review_time_counts_toward_it(self):
        self.bot.cfg['delays'].update(start_time_delay_minutes='Auto',disable_startup_warnings=True)
        clock=[100.0]
        with mock.patch('executor.trade_bot.time.monotonic',side_effect=lambda:clock[0]), \
             mock.patch.object(self.bot,'_predict_hold_wait',return_value=3600), \
             mock.patch.object(self.bot,'_sleep_with_progress') as sleep:
            self.bot.start(wait_for_review=True);self.wait_ready()
            clock[0]+=600;self.bot.resume_prepared();self.bot._thread.join(timeout=3)
        self.assertTrue(any(call.args[0]==3000 for call in sleep.call_args_list),sleep.call_args_list)
        self.assertEqual(len(self.client.sent),1)

    def test_sending_replaces_the_previous_wait_summary(self):
        self.bot.cfg['delays'].update(start_time_delay_minutes='Auto',disable_startup_warnings=True)
        observations=[];send=self.client.execute_trade_send
        def capture(*args,**kwargs):
            observations.append(self.bot.status())
            return send(*args,**kwargs)
        def wait(seconds,label):
            self.bot._set_phase('waiting',label+' - 0m 30s remaining')
        with mock.patch.object(self.bot,'_predict_hold_wait',return_value=60), \
             mock.patch.object(self.bot,'_sleep_with_progress',side_effect=wait), \
             mock.patch.object(self.client,'execute_trade_send',side_effect=capture):
            self.bot.start(wait_for_review=True);self.wait_ready()
            self.bot.resume_prepared();self.bot._thread.join(timeout=3)
        self.assertEqual(len(observations),1)
        self.assertEqual(observations[0]['phase'],'sending')
        self.assertEqual(observations[0]['summary'],'Sending trades…')

    def test_http_prepare_and_start_resume_the_same_real_worker(self):
        from webui import server as srv
        entry={'path':'custom','group_name':'DownTest1','payload':{'offer':{'50':1},'require':{'60':1},'offer_robux':0,'require_robux':0}}
        ctx={'bot':self.bot,'cfg':self.bot.cfg,'client':self.client}
        with mock.patch.object(srv,'_build_context',return_value=ctx), \
             mock.patch.object(srv.state,'load_queue',return_value=[entry]), \
             mock.patch.object(srv,'_prepare_send_pricing'), \
             mock.patch.object(srv.core_config,'config_path',return_value=str(Path(self._tmp)/'config.json')):
            http=srv.create_app().test_client()
            response=http.post('/api/send/prepare',json={})
            self.assertEqual(response.status_code,200,response.get_json())
            self.wait_ready();worker=self.bot._thread;lookups=self.owners.call_count
            self.assertEqual(self.client.sent,[])
            response=http.post('/api/send/start',json={})
            self.assertEqual(response.status_code,200,response.get_json())
            self.bot._thread.join(timeout=3)
        self.assertIs(self.bot._thread,worker)
        self.assertEqual(self.owners.call_count,lookups)
        self.assertEqual(len(self.client.sent),1)
