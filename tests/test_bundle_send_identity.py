import unittest
import tempfile
from unittest import mock

from core.roblox_api import RobloxClient


class BundleSendIdentityTests(unittest.TestCase):
    def test_bundle_recipe_uses_cloud_uaid_ccid_pair_not_numeric_item_id(self):
        from core import state
        from executor.trade_bot import TradeBotService
        from tests.test_trade_bot import CFG, FakeClient
        cloud = object.__new__(RobloxClient)
        cloud.cloud_api_key = "fixture"
        cloud._log = lambda _: None
        response = mock.Mock(status_code=200, json=lambda: {
            "inventoryItems": [{"assetDetails": {
                "assetId": 162200666, "instanceId": "123",
                "collectibleDetails": {"instanceId": "target-ccid"}}}]})
        client = FakeClient()
        client.fetch_cloud_v2_inventory = lambda uid: RobloxClient.fetch_cloud_v2_inventory(cloud, uid)
        client.execute_trade_send = mock.Mock(return_value=True)
        with tempfile.TemporaryDirectory() as scratch, \
                mock.patch.object(state, "data_dir", return_value=scratch), \
                mock.patch("core.roblox_api.requests.get", return_value=response):
            state.save_trade_groups([{
                "name": "DownBundle1", "offer": {"50": 1},
                "require": {"504989506044": 1},
                "offer_robux": 0, "require_robux": 0}])
            service = TradeBotService(client, CFG, log_fn=lambda _: None)
            service.fetch_own_inventory()
            trades = service.generate_trade_types()
            with mock.patch.object(service, "_post_trade_card"):
                self.assertTrue(service.send_trade(
                    222, "fixture", ["123"], "DownBundle1", trades))
            payload = client.execute_trade_send.call_args.args[0]
            self.assertEqual(payload["senderOffer"]["collectibleItemInstanceIds"], ["cc-1"])
            self.assertEqual(payload["recipientOffer"]["collectibleItemInstanceIds"], ["target-ccid"])
            client.execute_trade_send.reset_mock()
            self.assertFalse(service.send_trade(
                222, "fixture", ["wrong-owner-uaid"], "DownBundle1", trades))
            client.execute_trade_send.assert_not_called()

    def test_tradable_instance_inherits_parent_metadata_without_copy_identity(self):
        client = object.__new__(RobloxClient)
        client.roblox_session = mock.Mock()
        client.roblox_session.get.return_value = mock.Mock(
            status_code=200, text="", json=lambda: {
                "items": [{
                    "itemTarget": {"targetId": "504989506044", "itemType": "Bundle"},
                    "itemName": "Fixture face",
                    "instances": [{
                        "collectibleItemInstanceId": "own-ccid",
                        "isOnHold": False,
                    }],
                }],
                "nextPageCursor": None,
            })
        rows = list(client.iter_tradable_items(7))
        self.assertEqual(rows[0]["itemTarget"]["targetId"], "504989506044")
        self.assertEqual(rows[0]["itemTarget"]["itemType"], "Bundle")
        self.assertEqual(rows[0]["itemName"], "Fixture face")
        self.assertEqual(rows[0]["collectibleItemInstanceId"], "own-ccid")
        self.assertFalse(rows[0]["isOnHold"])

    def test_child_fields_win_and_parent_cannot_invent_per_copy_fields(self):
        client = object.__new__(RobloxClient)
        client.roblox_session = mock.Mock()
        client.roblox_session.get.return_value = mock.Mock(
            status_code=200, text="", json=lambda: {
                "items": [{
                    "itemTarget": {"targetId": "bundle", "itemType": "Bundle"},
                    "collectibleItemInstanceId": "wrong-parent",
                    "isOnHold": True,
                    "instances": [{"itemName": "Child", "isOnHold": False}],
                }],
                "nextPageCursor": None,
            })
        row, = client.iter_tradable_items(7)
        self.assertEqual(row["itemName"], "Child")
        self.assertNotIn("collectibleItemInstanceId", row)
        self.assertFalse(row["isOnHold"])


if __name__ == "__main__":
    unittest.main()
