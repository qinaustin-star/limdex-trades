"""Offline, source-specific Rolimons contracts. No real client initialization."""
import asyncio
import copy
from contextlib import ExitStack
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

from core.roblox_api import RobloxClient
from core import trade_card, discord_bot
from executor.trade_bot import TradeBotService
from finders.upgrade_finder import build_rolimons_pool
import rolimons
from webui import server

SAMPLES = json.loads((Path(__file__).parent / "fixtures" / "rolimons_schema_samples.json").read_text(encoding="utf-8"))


class PageResponse:
    status = 200

    def __init__(self, variables):
        self.html = "<script>" + "".join("var " + name + "=" + json.dumps(value) + ";" for name, value in variables.items()) + "</script>"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def text(self):
        return self.html


class RolimonsSchemaContracts(unittest.TestCase):
    def setUp(self):
        self.raw = copy.deepcopy(SAMPLES)
        patcher = mock.patch("requests.sessions.Session.request", side_effect=AssertionError("offline contract"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_v3_adapter_merge_cache_and_bundle_membership(self):
        client = RobloxClient.__new__(RobloxClient)
        client._log = mock.Mock()
        response = mock.Mock(status_code=200)
        response.json.return_value = self.raw["api_v3"]
        client.rolimons_session = mock.Mock()
        client.rolimons_session.get.return_value = response
        data = client.fetch_rolimons_item_details()
        self.assertEqual(client.bundle_ids, {"939596", "28384435221791"})
        self.assertEqual(data["139578207"][7], 1)
        self.assertIs(client.fetch_rolimons_item_details(), data)
        client.rolimons_session.get.assert_called_once()

    def test_v3_pool_effective_values_flags_acronym_and_demand(self):
        pool = build_rolimons_pool(self.raw["api_v3"])
        self.assertEqual((pool[139578207]["value"], pool[139578207]["rap"], pool[139578207]["is_projected"], pool[139578207]["is_valued"]),
                         (38374, 38374, True, False))
        self.assertEqual((pool[1029025]["value"], pool[1029025]["acronym"], pool[1029025]["demand"], pool[1029025]["is_projected"]),
                         (450000, "CF", 4, False))
        self.assertTrue(pool[939596]["is_bundle"])
        flat = {**self.raw["api_v3"]["assets"], **self.raw["api_v3"]["bundles"]}
        self.assertTrue(build_rolimons_pool(flat, bundle_ids=self.raw["api_v3"]["bundles"])[939596]["is_bundle"])

    def test_v3_pool_does_not_treat_strings_as_projected(self):
        for flag in (-1, 0, "false", "1"):
            with self.subTest(flag=flag):
                self.raw["api_v3"]["assets"]["139578207"][7] = flag
                self.assertFalse(build_rolimons_pool(self.raw["api_v3"])[139578207]["is_projected"])

    def test_catalog_page_adapter_uses_nineteen_and_twenty_one(self):
        session = SimpleNamespace(get=lambda url: PageResponse({"item_details": self.raw["catalog_page"]}))
        rows = asyncio.run(rolimons.generic_item_info(session=session))
        projected = rows["1:139578207"]
        self.assertEqual((projected.item_name, projected.rap, projected.value, projected.projected),
                         ("Tri-Laser 333", 38374, None, 1))
        valued = rows["1:1029025"]
        self.assertEqual((valued.acronym, valued.value, valued.demand, valued.trend, valued.projected),
                         ("CF", 450000, 4, 2, None))
        self.assertEqual(rows["1:1031429"].rare, 1)
        self.assertEqual(rows["2:939596"].asset_type_id, "bundle:4")
        self.assertEqual(projected.thumbnail_url_lg, self.raw["catalog_page"]["1:139578207"][23])

    def test_item_page_named_object_is_accepted_without_losing_classification(self):
        # Only the public scalar item object is under test. Historical/player
        # collections are deliberately excluded from fixtures and mocked here.
        variables = {"item_details_data": self.raw["item_page"], "value_changes": []}
        for name in ("history_data", "sales_data", "ownership_data", "hoards_data", "bc_copies_data", "all_copies_data"):
            variables[name] = {}
        session = SimpleNamespace(get=lambda url: PageResponse(variables))
        with ExitStack() as stack:
            for method in ("history_data", "sales_data", "ownership_data", "hoards_data", "bc_copies_data", "all_copies_data", "value_changes"):
                stack.enter_context(mock.patch.object(rolimons.helpers.Parse.Item, method, return_value=[]))
            row = asyncio.run(rolimons.item_info("139578207", session=session))
        self.assertEqual((row.item_name, row.rap, row.value, row.projected), ("Tri-Laser 333", 38374, None, 1))

    def test_thumbnail_adapter_keeps_asset_and_bundle_routes_distinct(self):
        client = RobloxClient.__new__(RobloxClient)
        client._log = mock.Mock()
        responses = []
        for name in ("asset_thumbnails", "bundle_thumbnails"):
            response = mock.Mock()
            response.json.return_value = self.raw[name]
            responses.append(response)
        client._thumbnail_get = mock.Mock(side_effect=responses)
        rows = client.fetch_thumbnails([139578207, "939596"], bundle_ids={"939596"})
        self.assertEqual(set(rows), {"139578207", "939596"})
        urls = [call.args[0] for call in client._thumbnail_get.call_args_list]
        self.assertIn("/v1/assets?assetIds=139578207", urls[0])
        self.assertIn("/v1/bundles/thumbnails?bundleIds=939596", urls[1])

    def test_tradable_items_documented_nested_instance_shape(self):
        # Synthetic instance follows trades.roblox.com/docs/json/v2, never
        # a captured player inventory. CCID is intentionally nonfunctional.
        instance = {"collectibleItemInstanceId": "offline-instance", "itemTarget": {"itemType": "Bundle", "targetId": "939596"}, "itemName": "The Jade Catseye", "isOnHold": False}
        response = mock.Mock(status_code=200)
        response.json.return_value = {"items": [{"instances": [instance]}], "nextPageCursor": None}
        client = RobloxClient.__new__(RobloxClient)
        client.roblox_session = mock.Mock()
        client.roblox_session.get.return_value = response
        self.assertEqual(list(client.iter_tradable_items(0)), [instance])

    def test_sent_trade_card_adapter_preserves_v3_projected_status(self):
        bot = TradeBotService.__new__(TradeBotService)
        bot.bot_token = "offline-placeholder"
        bot.bot_channel = "offline-placeholder"
        bot.client = SimpleNamespace(rolimons_item_values=self.raw["api_v3"]["assets"])
        bot._item_name = lambda asset_id: bot.client.rolimons_item_values[str(asset_id)][0]
        bot.print = mock.Mock()
        with mock.patch.object(trade_card, "render_trade_card", return_value=b"offline-png") as render, mock.patch.object(discord_bot, "post", return_value=(True, 200, "")):
            bot._post_trade_card(0, "offline", {139578207: 1}, 0, {1029025: 1}, 0)
        render.assert_called_once()
        trade = render.call_args.args[0]
        self.assertEqual((trade["offer_value"], trade["offer_rap"]), (38374, 38374))
        self.assertTrue(trade["offer_items"][0]["is_projected"])
        self.assertFalse(trade["request_items"][0]["is_projected"])

    def test_catalog_consumer_keeps_bundle_thumbnail_namespace(self):
        client = RobloxClient.__new__(RobloxClient)
        client._log = mock.Mock()
        client.rolimons_item_values = {**self.raw["api_v3"]["assets"], **self.raw["api_v3"]["bundles"]}
        client.bundle_ids = set(self.raw["api_v3"]["bundles"])
        thumbnail_response = mock.Mock()
        thumbnail_response.json.return_value = self.raw["bundle_thumbnails"]
        client._thumbnail_get = mock.Mock(return_value=thumbnail_response)
        with mock.patch.object(server, "_build_context", return_value={"client": client, "cfg": {}}), mock.patch.object(server.ccid_gate, "_load_images_cache", return_value={}), mock.patch.object(server.ccid_gate, "_save_images_cache"), mock.patch.object(server, "_log_line"):
            response = server.create_app().test_client().get("/api/catalog/search?q=939596")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["rows"][0]["id"], 939596)
        client._thumbnail_get.assert_called_once()
        self.assertIn("/v1/bundles/thumbnails?bundleIds=939596", client._thumbnail_get.call_args.args[0])

    def test_preview_preserves_raw_minus_one_value(self):
        client = mock.Mock()
        client.fetch_rolimons_item_details.return_value = self.raw["api_v3"]["assets"]
        client.fetch_user_thumbnails.return_value = {}
        bot = SimpleNamespace(last_user_priority=[{"user_id": 0, "trade_types": ["offline"]}])
        groups = [{"name": "offline", "offer": {139578207: 1}, "require": {1029025: 1}}]
        with mock.patch.object(server, "_build_context", return_value={"client": client, "bot": bot, "cfg": {}}), mock.patch.object(server.state, "load_trade_groups", return_value=groups), mock.patch.object(server.state, "store_path", return_value="offline-unused"), mock.patch.object(server, "open", side_effect=FileNotFoundError, create=True), mock.patch.object(server.ccid_gate, "load_images_cache", return_value={}), mock.patch.object(server, "_log_line"):
            response = server.create_app().test_client().get("/api/users/preview")
        self.assertEqual(response.status_code, 200)
        trade = response.get_json()["preview"][0]["trades"][0]
        self.assertEqual(trade["offer_value"], -1)
        self.assertEqual(trade["required_value"], 450000)


if __name__ == "__main__":
    unittest.main()
