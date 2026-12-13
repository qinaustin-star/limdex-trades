"""GET /api/users/preview + export-save fixed-name + ccid name fallback.

Route closures call module-level _build_context at request time, not at create
time, so patches must stay ACTIVE while the request runs. `_build_export_text`
is nested inside create_app, so it is exercised through routes, never as a
module attribute.
"""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from core import config as core_config
from webui import server as srv


def _cfg():
    return {"credentials": {"roblox_cookie": "C", "opt_secret": "T",
                            "roblox_cloud_api_key": "K"},
            "rolimons": {"roli_data": "RD", "roli_verification": "RV"},
            "app": {"user_id": 1}}


class _Bot:
    pass


class BaseTest(unittest.TestCase):
    def setUp(self):
        provider = mock.Mock()
        provider.catalog.return_value = {"items": {}, "fetched_at": 0,
                                         "stale": False, "revision": 0}
        patch = mock.patch.object(srv, "_routility_service", return_value=provider)
        patch.start()
        self.addCleanup(patch.stop)
        srv._ctx.clear()
        srv.ccid_gate._load_memo = (None, None)
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.p = mock.patch.object(core_config, "ensure_ready", lambda: _cfg())
        self.p.start()
        self.addCleanup(self.p.stop)
        bot = _Bot()
        bot._ccid_asset = {}
        cli = mock.MagicMock()
        cli.fetch_rolimons_item_details.return_value = {
            "50": ["Silverthorn Antlers", "SA", 1, 100],
            "51": ["Dark Minion", "DM", 1, 250]}
        cli.fetch_user_thumbnails.return_value = {"7": "a7"}
        self.cli = cli
        self.bot = bot
        ctx = {"cfg": _cfg(), "client": cli, "bot": bot,
               "sig": ["C"], "log": []}
        self.ctx = ctx
        self.cm = mock.patch.object(srv, "_build_context", return_value=ctx)
        self.cm.start()
        self.addCleanup(self.cm.stop)
        self.app = srv.create_app()
        self.app.config["TESTING"] = True
        self.c = self.app.test_client()

    def _state(self):
        st = mock.MagicMock()
        # ccid_gate holds its own `state` import - the preview's image cache
        # loads through it, so both module refs need the same mock
        for mod in (srv, srv.ccid_gate):
            p = mock.patch.object(mod, "state", st)
            p.start()
            self.addCleanup(p.stop)
        return st


class TestUsersPreview(BaseTest):
    def test_compact_preview_keeps_all_users_and_shares_trade_details(self):
        st=self._state();st.load_trade_groups.return_value=[{'name':'growth','offer':{'50':1},'require':{'51':1}}]
        st.store_path.side_effect=lambda p:os.path.join(self.tmp,p)
        self.bot.last_user_priority=[{'user_id':i,'username':f'user{i}','oldest_days':2,'trade_types':['growth']} for i in range(1,1001)]
        with mock.patch.object(srv,'_item_badge_snapshot',return_value={'items':{}}):
            result=self.c.get('/api/users/preview?compact=1').get_json()
        self.assertEqual(len(result['preview']),1000)
        self.assertNotIn('trades',result['preview'][0])
        self.assertEqual(list(result['trades_by_name']),['growth'])
        self.assertEqual(result['trades_by_name']['growth']['offer'][0]['id'],'50')
        self.cli.fetch_user_thumbnails.assert_called_once()
        self.assertEqual(len(self.cli.fetch_user_thumbnails.call_args.args[0]),12)

    def test_avatars_only_accept_a_bounded_set_of_prepared_users(self):
        self.bot.last_user_priority=[{'user_id':7}]
        for ids in ('','0','-1','bad','7,'*13+'7','8'):
            self.assertEqual(self.c.get('/api/users/avatars',query_string={'ids':ids}).status_code,400)
        self.cli.fetch_user_thumbnails.assert_not_called()
        response=self.c.get('/api/users/avatars?ids=7')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.get_json()['avatars'],{'7':'a7'})

    def test_no_preview_yet_gives_error_and_empty(self):
        self.bot.last_user_priority = None
        resp = self.c.get("/api/users/preview")
        j = resp.get_json()
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(j["preview"], [])
        self.assertIn("no preview", j["error"])

    def test_completed_preview_without_matches_is_successful(self):
        self.bot.last_user_priority = []
        resp = self.c.get("/api/users/preview")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json(), {"preview": [], "preview_truncated": False})
        self.cli.fetch_user_thumbnails.assert_not_called()

    def test_preview_only_reports_truncation_when_users_are_omitted(self):
        st = self._state()
        st.load_trade_groups.return_value = []
        st.store_path.side_effect = lambda p: os.path.join(self.tmp, p)
        for count in (100, 101):
            with self.subTest(count=count), mock.patch.object(
                srv, "_item_badge_snapshot", return_value={"items": {}}
            ):
                self.bot.last_user_priority = [
                    {"user_id": i, "trade_types": []} for i in range(1, count + 1)
                ]
                result = self.c.get("/api/users/preview").get_json()
                self.assertEqual(len(result["preview"]), count)
                self.assertEqual(result["preview"][-1]["rank"], count)
                self.assertEqual(result["preview_truncated"], False)

    def test_preview_enriches_items(self):
        self.bot.last_user_priority = [
            {"user_id": 7, "username": "alice", "oldest_days": 3,
             "trade_types": ["growth"]}]
        st = self._state()
        st.load_trade_groups.return_value = [
            {"name": "growth", "offer": {50: 1}, "require": {51: 2},
             "offering_robux": 10, "required_robux": 5}]
        st.store_path.side_effect = lambda p: os.path.join(self.tmp, p)
        with open(os.path.join(self.tmp, "item_names_cache.json"), "w") as f:
            json.dump({"50": "Silverthorn Antlers", "51": "Dark Minion"}, f)
        _imgdir = os.path.join(self.tmp, "item caches")
        os.makedirs(_imgdir, exist_ok=True)
        # This used to write data/item_images_cache.json, a file nothing reads,
        # so the test passed against a fixture the real app ignores.
        with open(os.path.join(_imgdir, "item_images_cache.json"), "w") as f:
            json.dump({"50": "img50"}, f)
        with mock.patch.object(srv, "_item_badge_snapshot", return_value={
                "items": {"50": ["projected"], "51": []}}):
            j = self.c.get("/api/users/preview").get_json()
        self.assertEqual(j["item_badges"], {"50": ["projected"], "51": []})
        u = j["preview"][0]
        self.assertEqual(u["rank"], 1)
        self.assertEqual(u["avatar"], "a7")
        t = u["trades"][0]
        self.assertEqual([i["name"] for i in t["offer"]],
                         ["Silverthorn Antlers"])
        self.assertEqual(t["offer"][0]["image"], "img50")
        self.assertEqual(t["required"][0]["value"], 250)
        self.assertEqual(t["required"][0]["qty"], 2)
        self.assertEqual(t["offer_value"], 110)
        self.assertEqual(t["required_value"], 505)
        self.assertEqual(t["profit"], 395)

    def test_preview_raw_values_and_canonical_robux(self):
        self.cli.fetch_rolimons_item_details.return_value = {
            "50": ["Silverthorn Antlers", "SA", 1, 100],
            "51": ["Dark Minion", "DM", 1, 250],
            "60": ["RapOnly", "RO", 500, -1]}
        self.bot.last_user_priority = [
            {"user_id": 7, "username": "alice", "oldest_days": 3,
             "trade_types": ["growth"]}]
        st = self._state()
        st.load_trade_groups.return_value = [
            {"name": "growth",
             "offer": {"50": 1, "60": 2}, "require": {"51": 1, "60": 3},
             "offer_robux": 10, "require_robux": 5,
             "offering_robux": 999, "required_robux": 999}]
        st.store_path.side_effect = lambda p: os.path.join(self.tmp, p)
        j = self.c.get("/api/users/preview").get_json()
        t = j["preview"][0]["trades"][0]
        rap_offered = next(i for i in t["offer"] if i["id"] == "60")
        self.assertEqual(rap_offered["value"], -1)
        rap_required = next(i for i in t["required"] if i["id"] == "60")
        self.assertEqual(rap_required["value"], -1)
        val_row = next(i for i in t["offer"] if i["id"] == "50")
        self.assertEqual(val_row["value"], 100)
        self.assertEqual(t["offering_robux"], 10)
        self.assertEqual(t["required_robux"], 5)
        self.assertEqual(t["offer_value"], 108)
        self.assertEqual(t["required_value"], 252)
        self.assertEqual(t["profit"], 144)

        st.load_trade_groups.return_value = [
            {"name": "growth",
             "offer": {"50": 1, "60": 2}, "require": {"51": 1},
             "offer_robux": 0, "require_robux": 5,
             "offering_robux": 999, "required_robux": 5}]
        j = self.c.get("/api/users/preview").get_json()
        t = j["preview"][0]["trades"][0]
        self.assertEqual(t["offering_robux"], 0)
        self.assertEqual(t["offer_value"], 98)
        self.assertEqual(t["required_value"], 255)

    def test_preview_legacy_robux_keys_still_read(self):
        self.bot.last_user_priority = [
            {"user_id": 7, "username": "alice", "oldest_days": 3,
             "trade_types": ["growth"]}]
        st = self._state()
        st.load_trade_groups.return_value = [
            {"name": "growth", "offer": {50: 1}, "require": {51: 1},
             "offering_robux": 40, "required_robux": 10}]
        st.store_path.side_effect = lambda p: os.path.join(self.tmp, p)
        j = self.c.get("/api/users/preview").get_json()
        t = j["preview"][0]["trades"][0]
        self.assertEqual(t["offering_robux"], 40)
        self.assertEqual(t["required_robux"], 10)
        self.assertEqual(t["offer_value"], 140)
        self.assertEqual(t["required_value"], 260)


class TestExportSaveFixedName(BaseTest):
    def test_save_overwrites_fixed_name_and_purges_old(self):
        out = self.tmp
        st = self._state()
        st.store_path.return_value = out
        old = os.path.join(out, "drops_excluded_20240101_000000.txt")
        with open(old, "w") as f:
            f.write("x")
        resp = self.c.post("/api/export/save")
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertEqual(os.listdir(out), ["drops_excluded.txt"])
        with open(old, "w") as f:
            f.write("x")
        resp = self.c.post("/api/export/save")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(os.listdir(out), ["drops_excluded.txt"],
                         "stamp must stay single-file")


class TestCcidNameFallback(BaseTest):
    def test_unknown_ccid_maps_to_asset_name(self):
        self.bot._ccid_asset = {"cc-z": 50}
        st = self._state()
        st.store_path.return_value = self.tmp
        st.session_hard_ccids = {"cc-z"}
        st.session_upgrade_ccids = set()
        resp = self.c.post("/api/export/save")
        self.assertEqual(resp.status_code, 200)
        out = st.store_path("exports")
        with open(os.path.join(out, "drops_excluded.txt")) as fh:
            body = fh.read()
        self.assertIn("Silverthorn Antlers", body)
        self.assertIn("cc-z", body)


if __name__ == "__main__":
    unittest.main()
