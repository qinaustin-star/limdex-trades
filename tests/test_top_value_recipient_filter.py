from copy import deepcopy
import threading
from unittest import mock
from tests.test_trade_bot import _StableTmpTestCase, FakeClient, CFG, _seed_group
from executor.trade_bot import TradeBotService
from core import state


class RecipientFilterTests(_StableTmpTestCase):
    def service(self,n=100):
        cfg=deepcopy(CFG)
        cfg["filters"]["exclude_top_value_count"]=n
        return TradeBotService(FakeClient(),cfg,log_fn=lambda s:None)

    def test_zero_does_not_read_list_and_each_count_uses_ordered_prefix(self):
        ids=tuple(str(n) for n in range(10000,12000))
        for count in (0,100,200,500,1000,2000):
            svc=self.service(count)
            self.assertTrue(hasattr(svc,"_load_recipient_exclusions"),
                            "Per-run exclusion admission is missing")
            with mock.patch("core.top_value_exclusions.TopValueExclusions.load",
                            return_value={"ranked_user_ids":ids,"from_cache":True,
                                          "persisted":True,"fetched_at":1}) as load:
                self.assertTrue(svc._load_recipient_exclusions())
                self.assertEqual(svc._excluded_user_ids,frozenset(str(n) for n in range(10000,10000+count)))
                self.assertEqual(load.call_count, int(count>0))
            svc.cfg["filters"]["exclude_top_value_count"]=0
            self.assertTrue(svc._load_recipient_exclusions())
            self.assertEqual(svc._excluded_user_ids,frozenset())

    def test_filter_precedes_candidate_cap_without_mutating_raw_owners(self):
        svc=self.service()
        svc._excluded_user_ids=frozenset(str(n) for n in range(1,101))
        svc._recipient_exclusions_ready=True
        raw=[{"user_id":n,"username":"synthetic","last_online_days":1,"days_owned":5,"uaid":str(n)}
             for n in range(1,202)]
        with mock.patch.object(svc,"_get_raw_item_owners",return_value=raw):
            owners=svc.get_item_owners(50,max_users=100)
        self.assertEqual(len(raw),201)
        self.assertEqual(len(owners),100)
        self.assertEqual(owners[0]["user_id"],101)
        self.assertEqual(owners[-1]["user_id"],200)

    def test_direct_send_and_dry_run_fail_closed_before_any_target_work(self):
        _seed_group()
        svc=self.service()
        svc._excluded_user_ids=frozenset({"222"})
        for ready in (False,True):
            svc._recipient_exclusions_ready=ready
            for dry in (False,True):
                for name in ("DownTest1","UpTest1","Custom1"):
                    types=[{"type":name,"config_name":name,"sig":"example"}]
                    with mock.patch.object(svc,"_target_inventory",side_effect=AssertionError("target fetched")):
                        self.assertFalse(svc.send_trade(222,"synthetic",[],name,types,dry_run=dry))
        self.assertEqual(svc.client.sent,[])
        self.assertEqual(state.load_sent_trades(),{})
        self.assertEqual(state.load_trade_log(),[])

    def test_setup_overlaps_inventory_with_list_and_joins_before_search(self):
        svc=self.service()
        self.assertTrue(hasattr(svc,"_prepare_recipients_and_inventory"),
                        "Independent startup work is not overlapped")
        list_started=threading.Event()
        inventory_started=threading.Event()
        def load(*a,**kw):
            list_started.set()
            self.assertTrue(inventory_started.wait(2))
            return {"ranked_user_ids":tuple(str(n) for n in range(10000,10100)),
                    "from_cache":False,"persisted":True,"fetched_at":1}
        def inventory():
            self.assertTrue(list_started.wait(2))
            inventory_started.set()
        with mock.patch("core.top_value_exclusions.TopValueExclusions.load",side_effect=load), \
             mock.patch.object(svc,"fetch_own_inventory",side_effect=inventory), \
             mock.patch.object(svc,"_validate_opt_secret"), \
             mock.patch.object(svc,"_cleanup_old_cache_files"):
            self.assertTrue(svc._prepare_recipients_and_inventory())
        self.assertTrue(svc._recipient_exclusions_ready)
        self.assertTrue(inventory_started.is_set())

    def test_failed_or_invalid_list_never_searches_or_sends(self):
        for count in (True,17,"100",100):
            svc=self.service(count)
            with mock.patch("core.top_value_exclusions.TopValueExclusions.load",
                            side_effect=RuntimeError("fixture unavailable")), \
                 mock.patch.object(svc,"find_candidates",side_effect=AssertionError("searched")), \
                 mock.patch.object(svc,"live_webhook",side_effect=AssertionError("announced")), \
                 mock.patch.object(svc,"_validate_opt_secret"), \
                 mock.patch.object(svc,"_cleanup_old_cache_files"):
                svc.run()
            self.assertFalse(svc._recipient_exclusions_ready)
            self.assertEqual(svc.client.sent,[])
