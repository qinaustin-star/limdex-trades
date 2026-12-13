"""Prepared runs must resume their reviewed snapshot or reject changed inputs."""
from copy import deepcopy
from pathlib import Path
import json
import threading
from unittest import mock

from core import state
from webui import server as srv
from tests.test_trade_bot import _StableTmpTestCase, CFG


class FakePreparedBot:
    def __init__(self):
        self.running=False;self.ready=False;self.starts=[];self.resumes=0;self.cancellations=0
        self._stop_event=threading.Event()
    def status(self):return {'running':self.running,'awaiting_review':self.ready}
    def start(self,**kwargs):self.starts.append(kwargs);self.running=True;self.ready=False
    def resume_prepared(self):
        if not self.starts[-1]['prepared_guard']():raise RuntimeError('Trades or run settings changed. Prepare again before starting.')
        self.ready=False;self.resumes+=1
    def cancel_preparation(self):self.cancellations+=1;self.running=False;self.ready=False


class PrepareApiTests(_StableTmpTestCase):
    def setUp(self):
        super().setUp();state.clear_session_exclusions();self.addCleanup(state.clear_session_exclusions)
        self.bot=FakePreparedBot();self.cfg=deepcopy(CFG);self.cfg.update(pricing={'display_value_basis':'rolimons_value'},app={'theme':'dark'})
        self.ctx={'cfg':self.cfg,'bot':self.bot,'client':mock.Mock()}
        self.entries=[{'path':'custom','group_name':'Test 1','contributionId':'one','payload':{'offer':{'50':1},'require':{'60':1},'offer_robux':0,'require_robux':0}}]
        for patcher in (mock.patch.object(srv,'_build_context',return_value=self.ctx),
                        mock.patch.object(srv.state,'load_queue',side_effect=lambda:deepcopy(self.entries)),
                        mock.patch.object(srv.core_config,'config_path',return_value=str(Path(self._tmp)/'config.json'))):
            patcher.start();self.addCleanup(patcher.stop)
        self.client=srv.create_app().test_client()

    def prepare(self):
        response=self.client.post('/api/send/prepare',json={});self.assertEqual(response.status_code,200,response.get_json())
        self.bot.ready=True

    def test_prepare_only_starts_the_worker_with_an_explicit_gate(self):
        self.prepare()
        self.assertTrue(self.bot.starts[-1]['wait_for_review'])
        self.assertTrue(self.bot.starts[-1]['prepared_guard']())
        self.assertEqual(self.bot.resumes,0)
        self.assertEqual(state.load_trade_groups()[0]['offer'],{'50':1})

    def test_edit_cancels_only_a_ready_preparation_without_changing_the_queue(self):
        self.bot.running=True
        self.assertEqual(self.client.post('/api/send/cancel-preparation').status_code,409)
        self.bot.running=False;self.prepare()
        before=deepcopy(self.entries)
        self.assertEqual(self.client.post('/api/send/cancel-preparation').status_code,200)
        self.assertEqual(self.bot.cancellations,1);self.assertEqual(self.entries,before)

    def test_copy_changes_cancel_preparation_but_are_rejected_during_sending(self):
        self.prepare()
        with mock.patch.dict(srv._ctx,{'bot':self.bot}),mock.patch.object(srv,'_gate_snapshot',return_value=[]):
            response=self.client.post('/api/gate/exclusion',json={'scope':'hard','ccid':'sample-copy','excluded':True})
            self.assertEqual(response.status_code,200,response.get_json())
            self.assertTrue(response.get_json()['preparation_cancelled']);self.assertEqual(self.bot.cancellations,1)
            self.assertIn('sample-copy',state.session_hard_ccids)
            self.bot.running=True;self.bot.ready=False
            response=self.client.post('/api/gate/exclusion',json={'scope':'hard','ccid':'other-copy','excluded':True})
            self.assertEqual(response.status_code,409);self.assertNotIn('other-copy',state.session_hard_ccids)

    def test_start_resumes_existing_worker_without_rebuilding_groups_or_pricing(self):
        self.prepare()
        with mock.patch.object(srv.state,'save_trade_groups') as save:
            response=self.client.post('/api/send/start',json={'dry_run':False})
        self.assertEqual(response.status_code,200,response.get_json())
        self.assertEqual(len(self.bot.starts),1);self.assertEqual(self.bot.resumes,1)
        save.assert_not_called()

    def test_reprepare_cancels_the_old_ready_worker_and_starts_another_gate(self):
        self.prepare();self.prepare()
        self.assertEqual(self.bot.cancellations,1)
        self.assertEqual(len(self.bot.starts),2)
        self.assertEqual(self.bot.resumes,0)

    def test_active_preparation_and_empty_queue_are_rejected(self):
        self.bot.running=True
        self.assertEqual(self.client.post('/api/send/prepare',json={}).status_code,409)
        self.bot.running=False;self.entries=[]
        self.assertEqual(self.client.post('/api/send/prepare',json={}).status_code,400)
        self.assertEqual(self.bot.starts,[])

    def test_queue_filter_credentials_and_copy_changes_reject_the_reviewed_plan(self):
        for change in ('queue','filter','credentials','copies','groups'):
            with self.subTest(change=change):
                self.bot.running=False;self.bot.ready=False;self.prepare()
                if change=='queue':self.entries[0]['payload']['offer_robux']+=1
                if change=='filter':self.cfg['filters']['last_online_max_days']+=1
                if change=='credentials':self.cfg['credentials']={'roblox_cookie':'changed-fixture-value'}
                if change=='copies':state.session_hard_ccids.add('new-exclusion')
                if change=='groups':state.save_trade_groups([])
                before=self.bot.resumes
                response=self.client.post('/api/send/start',json={})
                self.assertEqual(response.status_code,409,response.get_json())
                self.assertIn('Prepare again',response.get_json()['error'])
                self.assertEqual(self.bot.resumes,before)

    def test_theme_display_source_and_live_cap_changes_do_not_discard_matches(self):
        self.prepare();self.cfg['app']['theme']='light';self.cfg['pricing']['display_value_basis']='routility_value'
        self.cfg['trading_limits']['max_trades_sent']=7
        response=self.client.post('/api/send/start',json={})
        self.assertEqual(response.status_code,200,response.get_json())
        self.assertEqual(self.bot.resumes,1)

    def test_a_dry_run_request_cannot_release_a_real_prepared_run(self):
        self.prepare()
        response=self.client.post('/api/send/start',json={'dry_run':True})
        self.assertEqual(response.status_code,409)
        self.assertEqual(self.bot.resumes,0)

    def test_a_credential_change_on_disk_is_detected_even_if_the_context_is_held(self):
        self.cfg.clear();self.cfg.update(deepcopy(srv.core_config._DEFAULTS))
        path=Path(self._tmp)/'config.json';path.write_text(json.dumps(self.cfg),encoding='utf-8')
        self.prepare()
        latest=deepcopy(self.cfg);latest['credentials']['roblox_cookie']='rotated-fixture-cookie'
        path.write_text(json.dumps(latest),encoding='utf-8')
        response=self.client.post('/api/send/start',json={})
        self.assertEqual(response.status_code,409)
        self.assertEqual(self.bot.resumes,0)

    def test_non_object_requests_cannot_start_or_replace_a_prepared_run(self):
        self.prepare();before=len(self.bot.starts)
        for body in (False,0,[],['start'],'start'):
            for route in ('/api/send/start','/api/send/prepare'):
                response=self.client.post(route,json=body)
                self.assertEqual(response.status_code,400)
        self.assertEqual(len(self.bot.starts),before)
        self.assertEqual(self.bot.resumes,0)
        self.assertTrue(self.bot.ready)
