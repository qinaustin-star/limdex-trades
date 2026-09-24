"""Tests for setup save files (data\saves CRUD routes)."""

import os
import shutil
import tempfile
import unittest
from unittest import mock

from core import state
from webui import server as srv


class TestSetupSaves(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="saves_test_")
        patcher = mock.patch.object(state, "data_dir", lambda: self._tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        self.client = srv.create_app().test_client()

    def _list(self):
        return self.client.get("/api/saves").get_json()["saves"]

    def test_save_get_list_rename_delete(self):
        r = self.client.post("/api/saves",
                             json={"name": "My Save!", "data": {"assets": {"1": "50"}}})
        self.assertEqual(r.status_code, 200)
        r = self.client.post("/api/saves",
                             json={"name": "other", "data": {"assets": {}, "generated": 3}})
        self.assertEqual(r.status_code, 200)

        names = [s["name"] for s in self._list()]
        self.assertIn("My Save", names)          # sanitized (! stripped)
        other = [s for s in self._list() if s["name"] == "other"][0]
        self.assertEqual(other["generated"], 3)  # dropdown trade-count indicator

        data = self.client.get("/api/saves/My%20Save").get_json()
        self.assertEqual(data["assets"], {"1": "50"})
        self.assertEqual(data["version"], 1)

        r = self.client.post("/api/saves/rename", json={"from": "My Save", "to": "renamed"})
        self.assertEqual(r.get_json()["ok"], True)
        self.assertIn("renamed", [s["name"] for s in self._list()])
        self.assertNotIn("My Save", [s["name"] for s in self._list()])

        r = self.client.delete("/api/saves/renamed")
        self.assertEqual(r.get_json()["ok"], True)
        self.assertEqual(self.client.get("/api/saves/renamed").status_code, 404)

    def test_overwrite_same_name(self):
        self.client.post("/api/saves", json={"name": "a", "data": {"assets": {"1": "1"}}})
        self.client.post("/api/saves", json={"name": "a", "data": {"assets": {"2": "2"}}})
        self.assertEqual(len(self._list()), 1)
        data = self.client.get("/api/saves/a").get_json()
        self.assertEqual(data["assets"], {"2": "2"})

    def test_rejects_empty_and_missing(self):
        self.assertEqual(self.client.post("/api/saves", json={"name": "   ", "data": {}}).status_code, 400)
        self.assertEqual(self.client.post("/api/saves", json={"name": "x"}).status_code, 400)
        self.assertEqual(self.client.get("/api/saves/nope").status_code, 404)
        r = self.client.post("/api/saves/rename", json={"from": "", "to": "y"})
        self.assertEqual(r.status_code, 400)

    def test_traversal_neutralized(self):
        r = self.client.post("/api/saves", json={"name": "../evil", "data": {"a": 1}})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(os.path.exists(os.path.join(self._tmp, "evil.json")))
        self.assertTrue(os.path.exists(os.path.join(self._tmp, "saves", "evil.json")))

    def test_ran_upgrades_flag_round_trips(self):
        self.client.post("/api/saves", json={"name": "up", "data": {"ran_upgrades": True}})
        self.client.post("/api/saves", json={"name": "down", "data": {"ran_upgrades": False}})
        self.client.post("/api/saves", json={"name": "legacy", "data": {"assets": {}}})
        self.assertIs(self.client.get("/api/saves/up").get_json()["ran_upgrades"], True)
        self.assertIs(self.client.get("/api/saves/down").get_json()["ran_upgrades"], False)
        self.assertNotIn("ran_upgrades", self.client.get("/api/saves/legacy").get_json())


if __name__ == "__main__":
    unittest.main()
