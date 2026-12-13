import importlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace


class TopValueCacheTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("core.top_value_exclusions"),
                             "Ordered recipient snapshot loading is missing")
        self.mod=importlib.import_module("core.top_value_exclusions")
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"cache.json"
        p=mock.patch("core.state.store_path",return_value=str(self.path))
        p.start()
        self.addCleanup(p.stop)
        self.now=300000.0
        self.calls=[]
        self.pages=[{"page":p,"limit":100,"total":10000,"pages":100,
                     "players":[{"id":str(10000+p*100+n),"value":5000-n%7} for n in range(100)]}
                    for p in range(20)]
        def get(url,**kw):
            page=kw["params"]["page"]
            self.calls.append(page)
            body=self.pages[page]
            if isinstance(body,Exception):
                raise body
            return SimpleNamespace(json=lambda:body)
        p=mock.patch("core.routility_http.get",side_effect=get)
        p.start()
        self.addCleanup(p.stop)

    def load(self,n,**kw):
        return self.mod.TopValueExclusions(clock=lambda:self.now).load(n,**kw)

    def test_fetch_only_requested_count_and_reuse_larger_prefix(self):
        for n in (100,200,500,1000,2000):
            self.calls.clear()
            got=self.load(n)
            self.assertEqual(self.calls,list(range(n//100)))
            self.assertEqual(got["ranked_user_ids"][0],"10000")
            self.assertEqual(got["ranked_user_ids"][-1],str(9999+n))
            self.assertEqual(len(got["ranked_user_ids"]),n)
            self.assertTrue(got["persisted"])
        self.calls.clear()
        got=self.load(100)
        self.assertEqual(got["ranked_user_ids"][:2],("10000","10001"))
        self.assertTrue(got["from_cache"])
        self.assertEqual(self.calls,[])
        self.assertEqual(json.loads(self.path.read_text())["count"],2000)

    def test_ttl_boundary_future_corruption_and_no_filter_bypass(self):
        self.assertEqual(self.load(0)["ranked_user_ids"],())
        self.assertFalse(self.path.exists())
        self.load(100)
        self.calls.clear()
        self.now+=259199
        self.assertTrue(self.load(100)["from_cache"])
        self.assertEqual(self.calls,[])
        self.now+=1
        self.assertFalse(self.load(100)["from_cache"])
        self.assertEqual(self.calls,[0])
        for value in (True,float("inf"),self.now+100):
            doc=json.loads(self.path.read_text())
            doc["fetched_at"]=value
            self.path.write_text(json.dumps(doc))
            self.assertFalse(self.load(100)["from_cache"])
        self.path.write_text("x"*262145)
        self.assertFalse(self.load(100)["from_cache"])

    def test_failed_partial_duplicate_and_stop_preserve_previous_cache(self):
        self.load(100)
        old=self.path.read_bytes()
        for bad in (RuntimeError("offline"),{**self.pages[1],"page":0},
                    {**self.pages[1],"players":self.pages[0]["players"]},
                    {**self.pages[1],"players":[]},
                    {**self.pages[1],"players":[{"id":True,"value":5}]*100}):
            self.pages[1]=bad
            with self.assertRaises(self.mod.ExclusionsUnavailable):
                self.load(200)
            self.assertEqual(self.path.read_bytes(),old)
        with self.assertRaises(self.mod.ExclusionsUnavailable):
            self.load(200,stop_check=lambda:True)
        self.assertEqual(self.path.read_bytes(),old)

    def test_cache_validation_and_write_failure_keep_complete_memory_result(self):
        self.load(100)
        old=self.path.read_bytes()
        with mock.patch("os.replace",side_effect=OSError("read only")):
            got=self.load(200)
        self.assertEqual(len(got["ranked_user_ids"]),200)
        self.assertFalse(got["persisted"])
        self.assertEqual(self.path.read_bytes(),old)
        self.assertEqual(list(self.path.parent.glob("*.tmp")),[])
        for field,value in (("schema_version",True),("source","other"),("sort","rap"),
                            ("count",True),("ranked_user_ids",["1"]*100)):
            doc=json.loads(old)
            doc[field]=value
            self.path.write_text(json.dumps(doc))
            self.assertFalse(self.load(100)["from_cache"])
