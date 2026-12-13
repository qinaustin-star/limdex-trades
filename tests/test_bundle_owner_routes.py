import unittest
from unittest import mock

from core import config
from core.roblox_api import RobloxClient


class BundleOwnerRouteTests(unittest.TestCase):
    def client(self, status, text="var bc_copies_data = {\"num_bc_copies\":0,\"owner_ids\":[],\"bc_uaids\":[]};"):
        client = object.__new__(RobloxClient)
        client.rolimons_session = mock.Mock()
        client.rolimons_session.get.return_value = mock.Mock(
            status_code=status, text=text)
        return client

    def test_bundle_and_asset_use_typed_rolimons_routes(self):
        for is_bundle, expected in (
                (True, "https://www.rolimons.com/bundle/504989506044"),
                (False, "https://www.rolimons.com/item/1028606")):
            client = self.client(200)
            result = client.fetch_bc_copies_data(
                504989506044 if is_bundle else 1028606, is_bundle=is_bundle)
            self.assertEqual(result["num_bc_copies"], 0)
            self.assertEqual(client.rolimons_session.get.call_args.args[0], expected)

    def test_missing_page_metadata_raises_instead_of_verified_empty(self):
        client = self.client(200, "<html>no owner data</html>")
        with self.assertRaisesRegex(RuntimeError, "parse"):
            client.fetch_bc_copies_data(504989506044, is_bundle=True)

    def test_incomplete_object_is_not_accepted_as_valid_empty(self):
        client = self.client(200, "var bc_copies_data = {};")
        with self.assertRaisesRegex(RuntimeError, "malformed"):
            client.fetch_bc_copies_data(504989506044, is_bundle=True)

    def test_new_bundle_defaults_are_included_but_explicit_exclusion_survives(self):
        defaults = config._upgrade_loaded({})
        self.assertFalse(defaults["finders"]["combo"]["exclude_bundles"])
        self.assertFalse(defaults["finders"]["upgrade"]["exclude_bundles"])
        existing = config._upgrade_loaded({"finders": {
            "combo": {"exclude_bundles": True},
            "upgrade": {"exclude_bundles": True},
        }})
        self.assertTrue(existing["finders"]["combo"]["exclude_bundles"])
        self.assertTrue(existing["finders"]["upgrade"]["exclude_bundles"])


if __name__ == "__main__":
    unittest.main()
