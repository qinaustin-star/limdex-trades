"""/api/img disk cache: allowlist, fetch-miss-write, hit-serve, route wiring."""
import os
import unittest
from unittest.mock import patch

import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from core import imgcache

CDN = "https://t0.rbxcdn.com/180DAY-abc123"
PNG = b"\x89PNG\r\n\x1a\n" + b"fakepngbytes"


class _Resp:
    status_code = 200
    content = PNG


class AllowedTest(unittest.TestCase):
    def test_rbxcdn_ok(self):
        self.assertTrue(imgcache.allowed("https://t7.rbxcdn.com/x"))
        self.assertTrue(imgcache.allowed("https://rbxcdn.com/x"))

    def test_rejects_foreign(self):
        for u in ("https://evil.com/x", "http://t0.rbxcdn.com/x",
                  "https://rbxcdn.com.evil.com/x", "", None,
                  "ftp://t0.rbxcdn.com/x"):
            self.assertFalse(imgcache.allowed(u), u)


class GetTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._orig_dir = imgcache.state.data_dir
        imgcache.state.data_dir = lambda: self.tmp.name
        self.addCleanup(setattr, imgcache.state, "data_dir", self._orig_dir)

    def test_miss_fetches_then_hit_serves_disk(self):
        calls = []
        imgcache._fetcher = lambda *a, **k: (calls.append(1), _Resp())[1]
        self.addCleanup(setattr, imgcache, "_fetcher", None)
        p1 = imgcache.get(CDN)
        self.assertTrue(os.path.exists(p1))
        imgcache._fetcher = None  # second call must not touch the network
        self.assertEqual(p1, imgcache.get(CDN))
        self.assertEqual(1, len(calls))
        with open(p1, "rb") as f:
            self.assertEqual(PNG, f.read())

    def test_failed_fetch_caches_nothing(self):
        class Bad:
            status_code = 403
            content = b""
        imgcache._fetcher = lambda *a, **k: Bad()
        self.addCleanup(setattr, imgcache, "_fetcher", None)
        self.assertIsNone(imgcache.get(CDN))
        self.assertFalse(os.path.exists(imgcache._path(CDN)))

    def test_bad_url_never_fetches(self):
        imgcache._fetcher = lambda *a, **k: (_ for _ in ()).throw(AssertionError())
        self.addCleanup(setattr, imgcache, "_fetcher", None)
        self.assertIsNone(imgcache.get("https://evil.com/x"))

    def test_concurrent_misses_do_not_serialize(self):
        """The fetch used to run inside the write lock, so a fresh grid
        downloaded images one at a time (~1-2s each). Two misses on
        different URLs must be able to be in-flight together."""
        import threading
        gate = threading.Event()
        inside = threading.Barrier(2)
        def slow_fetch(*a, **k):
            inside.wait(5)          # deadlock if the second thread never arrives
            gate.wait(5)
            return _Resp()
        imgcache._fetcher = slow_fetch
        self.addCleanup(setattr, imgcache, "_fetcher", None)
        urls = [CDN + "/one", CDN + "/two"]
        results, errs = [], []
        def go(u):
            try:
                results.append(imgcache.get(u))
            except Exception as e:
                errs.append(e)
        ts = [threading.Thread(target=go, args=(u,)) for u in urls]
        for t in ts: t.start()
        gate.set()                  # both fetches started -> let them finish
        for t in ts: t.join(10)
        self.assertFalse(errs)
        self.assertEqual(2, len(results))
        self.assertTrue(all(p and os.path.exists(p) for p in results))

    def test_warm_prefetches_and_dedupes_with_get(self):
        """warm() fills the disk cache via the pool; a get() racing it waits
        on the same download - one CDN fetch, never two."""
        import threading, time
        calls, release = [], threading.Event()
        def fetcher(*a, **k):
            calls.append(1)
            release.wait(5)
            return _Resp()
        imgcache._fetcher = fetcher
        self.addCleanup(setattr, imgcache, "_fetcher", None)
        imgcache.warm([CDN])
        for _ in range(100):          # let the pool pick the task up
            if calls:
                break
            time.sleep(0.01)
        self.assertEqual(1, len(calls))
        release.set()
        p = imgcache.get(CDN)         # joins the in-flight download
        self.assertTrue(p and os.path.exists(p))
        self.assertEqual(1, len(calls))

    def test_mimetype_memoized_from_write(self):
        """Files written this session carry a real extension + memoized
        type - serving them must not re-open the file to sniff."""
        imgcache._fetcher = lambda *a, **k: _Resp()
        self.addCleanup(setattr, imgcache, "_fetcher", None)
        p = imgcache.get(CDN)
        self.assertTrue(p.endswith(".png"))
        with patch("core.imgcache.sniff_mime",
                   side_effect=AssertionError("sniffed a fresh write")):
            self.assertEqual("image/png", imgcache.mimetype(p))


class MimeTest(unittest.TestCase):
    def test_sniffs_png(self):
        import tempfile
        with tempfile.NamedTemporaryFile(delete=False, suffix=".bin") as f:
            f.write(PNG)
            path = f.name
        self.addCleanup(os.unlink, path)
        self.assertEqual("image/png", imgcache.sniff_mime(path))


class RouteTest(unittest.TestCase):
    def setUp(self):
        from webui import server
        self.app = server.create_app().test_client()

    def test_route_wired(self):
        # host header must look local or _local_only rejects it first
        r = self.app.get("/api/img?u=https://evil.com/x",
                         headers={"Host": "127.0.0.1"})
        self.assertEqual(400, r.status_code)


if __name__ == "__main__":
    unittest.main()
