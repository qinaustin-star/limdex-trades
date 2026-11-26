import threading
from copy import deepcopy
from pathlib import Path
from unittest import mock
from types import SimpleNamespace

from core import config, state
from webui import server
from executor.trade_bot import TradeBotService
from tests.test_trade_bot import _StableTmpTestCase, FakeClient, CFG


class RecipientSetupTests(_StableTmpTestCase):
    def setUp(self):
        super().setUp()
        self.cfg=config._deep_merge(config._DEFAULTS,deepcopy(CFG))
        self.bot=TradeBotService(FakeClient(),self.cfg,log_fn=lambda s:None)
        self.ctx={"cfg":self.cfg,"bot":self.bot,"client":self.bot.client,"log":[]}
        self.app=server.create_app().test_client()
        for target,value in (("webui.server._build_context",self.ctx),
                             ("core.config.config_path",str(Path(self._tmp)/"config.json"))):
            p=mock.patch(target,return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def test_strict_count_save_and_active_run_conflict_without_write(self):
        for n in (0,100,200,500,1000,2000):
            r=self.app.post("/api/config",json={"filters":{"exclude_top_value_count":n}})
            self.assertEqual(r.status_code,200)
            self.assertEqual(self.app.get("/api/config").json["filters"]["exclude_top_value_count"],n)
        old=Path(self._tmp,"config.json").read_bytes()
        for bad in (True,False,"100",100.5,-1,12,None,{},[]):
            r=self.app.post("/api/config",json={"filters":{"exclude_top_value_count":bad}})
            self.assertEqual(r.status_code,400,bad)
            self.assertEqual(Path(self._tmp,"config.json").read_bytes(),old)
        self.bot._status["running"]=True
        r=self.app.post("/api/config",json={"filters":{"exclude_top_value_count":100}})
        self.assertEqual(r.status_code,409)
        self.assertEqual(Path(self._tmp,"config.json").read_bytes(),old)

    def test_pricing_providers_overlap_and_wait_before_context_publication(self):
        self.assertTrue(hasattr(server,"_prepare_send_pricing"),
                        "Independent pricing providers still run serially")
        entered=[threading.Event(),threading.Event()]
        overlapped=[]
        def rolimons():
            entered[0].set()
            overlapped.append(entered[1].wait(2))
            return {"50":["A","",80,100]}
        def routility(**kwargs):
            entered[1].set()
            overlapped.append(entered[0].wait(2))
            return {"items":{"50":{"usd":2,"priceBasis":"usd"}},"fetched_at":1}
        self.bot.client.fetch_rolimons_item_details=rolimons
        self.bot.client.bundle_ids=set()
        with mock.patch("webui.server._routility_service",return_value=SimpleNamespace(catalog=routility)):
            server._prepare_send_pricing(self.ctx,[{"name":"T","offer":{"50":1},"require":{"50":1}}],
                                         {},lambda:False)
        self.assertEqual(overlapped,[True,True])
        self.assertEqual(self.bot._pricing_context_by_group["T"]["offer_usd"],"2")

    def test_setup_is_reserved_stoppable_and_double_start_rejected_until_worker_joined(self):
        entered=threading.Event()
        exited=threading.Event()
        ran=[]
        def prepare():
            entered.set()
            self.bot._stop_event.wait(2)
            exited.set()
        with mock.patch.object(self.bot,"run",side_effect=lambda **kw:ran.append(True)):
            try:
                self.bot.start(prepare=prepare)
            except TypeError:
                self.fail("Start cannot reserve and cancel provider setup")
            self.assertTrue(entered.wait(2))
            self.assertTrue(self.bot.status()["running"])
            with self.assertRaises(RuntimeError):
                self.bot.start(prepare=prepare)
            self.bot.stop()
            self.bot._thread.join(3)
        self.assertFalse(self.bot._thread.is_alive())
        self.assertTrue(exited.is_set())
        self.assertEqual(ran,[])
        self.assertFalse(self.bot.status()["running"])
