"""wizard-slim backend: combo server-fill + upgrade value_overrides passthrough."""
import unittest
from unittest import mock

from webui import server as srv


def _stub_ctx(details):
    class C:
        def fetch_rolimons_item_details(self):
            return details
    return {"client": C(), "cfg": {"finders": {"upgrade": {}}}}


class TestComboServerFill(unittest.TestCase):
    def setUp(self):
        srv._ctx.clear()
        # V3 layout: [name, acronym, rap, value, ...]
        self.details = {"101": ["Alpha", "ALP", 100, 250],
                        "102": ["Beta", "BET", -1, -1]}  # both invalid -> unfilled
        self.app = srv.create_app().test_client()

    def tearDown(self):
        srv._ctx.clear()

    def test_missing_value_filled_from_rolimons(self):
        self.details["103"] = ["Gamma", "GAM", 50, 100]
        with mock.patch.object(srv, "_build_context",
                               return_value=_stub_ctx(self.details)):
            r = self.app.post("/api/combo/generate", json={
                "items": [{"id": 101, "name": "Alpha", "acronym": "", "value_typed": ""},
                          {"id": 103, "name": "Gamma", "acronym": "", "value_typed": ""}],
                "targets": {"2": "350"}})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["results"])

    def test_explicit_typed_value_wins(self):
        called = {}
        real = srv.combo_finder.generate_combos
        def spy(items, *a, **k):
            called["v"] = items[0]["value_typed"]
            return []
        with mock.patch.object(srv, "_build_context",
                               return_value=_stub_ctx(self.details)), \
             mock.patch.object(srv.combo_finder, "generate_combos", side_effect=spy):
            self.app.post("/api/combo/generate", json={
                "items": [{"id": 101, "name": "A", "value_typed": "999"}],
                "targets": {}})
        self.assertEqual(called["v"], "999")

    def test_unfillable_items_rejected_400(self):
        with mock.patch.object(srv, "_build_context",
                               return_value=_stub_ctx(self.details)):
            r = self.app.post("/api/combo/generate", json={
                "items": [{"id": 102, "name": "Beta", "value_typed": ""}],
                "targets": {"2": "300"}})
        self.assertEqual(r.status_code, 400)

    def test_empty_items_400(self):
        r = self.app.post("/api/combo/generate", json={"items": [], "targets": {}})
        self.assertEqual(r.status_code, 400)


class TestUpgradeOverrides(unittest.TestCase):
    def setUp(self):
        srv._ctx.clear()
        self.app = srv.create_app().test_client()

    def tearDown(self):
        srv._ctx.clear()

    def test_overrides_threaded_to_finder(self):
        captured = {}
        def fake_generate(client, ucfg, uid, excluded_ccids=None, verbose=False,
                          value_overrides=None):
            captured["vo"] = value_overrides
            return [{"group_name": "UpT1"}]
        ctx = _stub_ctx({})
        with mock.patch.object(srv, "_build_context", return_value=ctx), \
             mock.patch.object(srv.upgrade_finder, "generate_upgrades",
                               side_effect=fake_generate):
            r = self.app.post("/api/upgrade/generate", json={
                "user_id": 7,
                "value_overrides": {"101": 5000}})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(captured["vo"], {"101": 5000})


if __name__ == "__main__":
    unittest.main()
