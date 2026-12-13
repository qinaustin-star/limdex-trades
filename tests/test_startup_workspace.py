"""Startup recovery never restores a running sender or private copy state."""
from copy import deepcopy
from pathlib import Path
from unittest import mock

from core import state, workspace
from core.config import _DEFAULTS
from webui import server as srv
from tests.test_trade_bot import _StableTmpTestCase


ENTRY = {'path':'custom','group_name':'Fixture','contributionId':'c42',
         'payload':{'offer':{'101':1},'require':{'202':1},'offer_robux':10,'require_robux':0},
         'generation':{'basis':'rolimons_value','pricing':{'effective_prices':{'101':'100','202':'200','303':'300'}}}}


class StartupWorkspaceTests(_StableTmpTestCase):
    def setUp(self):
        super().setUp()
        self.cfg=deepcopy(_DEFAULTS);self.cfg['app']['user_id']=77
        self.cfg['credentials']={'roblox_cookie':'DO-NOT-EMBED'}
        for patch in (mock.patch.object(srv.core_config,'ensure_ready',return_value=self.cfg),
                      mock.patch.dict(srv._ctx,{},clear=True),
                      mock.patch.object(state,'_queue',[]),
                      mock.patch.object(state,'_queue_contributions',[]),
                      mock.patch.object(state,'_queue_revision',0)):
            patch.start();self.addCleanup(patch.stop)
        self.client=srv.create_app().test_client()

    def saved(self):
        value=workspace.normalize({'setup':{'version':6,'pricing_inputs':{'rolimons_value':{'selected':['101']}}},
            'results':[deepcopy(ENTRY)],'queue':[deepcopy(ENTRY)],'step':3,'upgrade_basis':'routility_usd'},srv._setup_data)
        return workspace.save(value,77)

    def test_root_does_not_initialize_client_or_embed_credentials(self):
        with mock.patch.object(srv,'_build_context',side_effect=AssertionError('blocking warmup')):
            response=self.client.get('/')
        self.assertEqual(response.status_code,200)
        self.assertIn(b'data-booting',response.data)
        self.assertNotIn(b'DO-NOT-EMBED',response.data)
        self.assertLess(response.data.index(b'startup.css'),response.data.index(b'</head>'))

    def test_restore_recipes_inputs_and_order_without_starting_or_preparing(self):
        saved=self.saved()
        with mock.patch.object(srv,'_build_context',side_effect=AssertionError('must not start')):
            data=self.client.get('/api/workspace').get_json()
            self.assertEqual(data['summary'],{'review':1,'staged':1,'has_work':True})
            response=self.client.post('/api/workspace/restore',json={'id':saved['id']})
        self.assertEqual(response.status_code,200,response.get_json())
        restored=response.get_json()['workspace']
        self.assertEqual(restored['upgrade_basis'],'routility_usd')
        self.assertEqual(restored['setup']['pricing_inputs']['rolimons_value']['selected'],['101'])
        self.assertEqual(state.load_queue()[0]['payload'],ENTRY['payload'])
        self.assertFalse(srv._ctx)

    def test_server_queue_wins_stale_browser_snapshot(self):
        state.replace_queue_contributions([ENTRY])
        response=self.client.post('/api/workspace',json={'setup':{'version':6},'queue':[]})
        self.assertEqual(response.status_code,200,response.get_json())
        self.assertEqual(workspace.read()['queue'][0]['contributionId'],'c42')

    def test_other_account_cannot_restore(self):
        saved=self.saved();self.cfg['app']['user_id']=88
        self.assertIsNone(self.client.get('/api/workspace').get_json()['workspace'])
        self.assertEqual(self.client.post('/api/workspace/restore',json={'id':saved['id']}).status_code,409)

    def test_staging_is_saved_immediately_without_duplicating_review(self):
        self.saved()
        response=self.client.post('/api/queue',json={'contributions':[ENTRY],'revision':0})
        self.assertEqual(response.status_code,200,response.get_json())
        saved=workspace.read()
        self.assertEqual(saved['results'],[])
        self.assertEqual(saved['queue'][0]['contributionId'],'c42')
        self.assertEqual(saved['step'],4)

    def test_active_run_and_queue_cannot_be_overwritten(self):
        saved=self.saved()
        bot=mock.Mock();bot.status.return_value={'running':True}
        with mock.patch.dict(srv._ctx,{'bot':bot}):
            self.assertEqual(self.client.delete('/api/workspace').status_code,409)
            self.assertEqual(self.client.post('/api/workspace/restore',json={'id':saved['id']}).status_code,409)
        state.replace_queue_contributions([ENTRY])
        self.assertEqual(self.client.delete('/api/workspace').status_code,409)
        self.assertEqual(self.client.post('/api/workspace/restore',json={'id':saved['id']}).status_code,409)

    def test_corrupt_file_and_invalid_recipes_do_not_destroy_last_saved_copy(self):
        saved=self.saved()
        response=self.client.post('/api/workspace',json={'results':[{'path':'custom','payload':{'offer':{'1':5},'require':{'2':1}}}]})
        self.assertEqual(response.status_code,400)
        self.assertEqual(workspace.read()['id'],saved['id'])
        Path(state.store_path('workspace.json')).write_text('{bad',encoding='utf8')
        data=self.client.get('/api/workspace').get_json()
        self.assertIsNone(data['workspace']);self.assertIn('warning',data)

    def test_atomic_write_failure_keeps_previous_copy(self):
        saved=self.saved()
        with mock.patch.object(workspace.os,'replace',side_effect=OSError('fixture failure')):
            with self.assertRaises(OSError):workspace.save(saved,77)
        self.assertEqual(workspace.read()['id'],saved['id'])
        self.assertEqual(list(Path(self._tmp).glob('*.tmp')),[])

    def test_private_state_removed_and_catalog_trimmed(self):
        entry=deepcopy(ENTRY);entry['payload']['ccid']='private';entry['generation']['cookie']='secret'
        value=workspace.normalize({'results':[entry],'worker':{'running':True},
            'session_hard_ccids':['private'],'setup':{'version':6,'physical_copies':['private']}},srv._setup_data)
        self.assertNotIn('private',str(value));self.assertNotIn('secret',str(value))
        self.assertNotIn('worker',value)
        self.assertEqual(set(value['results'][0]['generation']['pricing']['effective_prices']),{'101','202'})
