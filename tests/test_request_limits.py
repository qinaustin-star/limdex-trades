"""Request body cap on the local web service.

MAX_CONTENT_LENGTH is a defence-in-depth layer behind the host/origin checks.
This app only listens on loopback and rejects foreign hosts and cross-site
writes, so nothing legitimate should ever come close to the limit - the largest
real payload is a save or the trade-group file at a few tens of KB, and the
multi-megabyte owner caches are read from disk and never posted.
"""
import unittest

from webui import server as srv


class TestRequestCap(unittest.TestCase):
    def setUp(self):
        self.app = srv.create_app().test_client()

    def test_cap_is_set(self):
        self.assertEqual(26 * 1024 * 1024,
                         srv.create_app().config["MAX_CONTENT_LENGTH"])

    def test_cap_is_generous_relative_to_real_payloads(self):
        """Guards against someone lowering it and breaking large saves."""
        cap = srv.create_app().config["MAX_CONTENT_LENGTH"]
        # a save holding 50k inventory items is well under 2 MB
        self.assertGreater(cap, 4 * 1024 * 1024)

    def test_oversized_post_is_rejected_not_accepted(self):
        r = self.app.post("/api/saves", data=b"x" * (27 * 1024 * 1024),
                          content_type="application/json")
        self.assertEqual(413, r.status_code)

    def test_ordinary_post_still_works(self):
        r = self.app.post("/api/saves", json={"name": "ok", "data": {}})
        self.assertEqual(200, r.status_code)


if __name__ == "__main__":
    unittest.main()
