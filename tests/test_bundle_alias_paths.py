import json
import os
import subprocess
import tempfile
import re
import unittest
from unittest import mock

from webui import server as srv


class BundleAliasPathTests(unittest.TestCase):
    def setUp(self):
        self.client = srv.create_app().test_client()
        self.pool = {504989506044: {
            "name": "Orange Starface", "acronym": "", "is_bundle": True,
            "value": 2848, "rap": 2848,
        }}
        client = mock.Mock()
        client.bundle_ids = {"504989506044"}
        client.fetch_thumbnails.return_value = {}
        ctx = {"client": client, "cfg": {"finders": {"upgrade": {}, "combo": {}}}}
        catalog = {"items": {"504989506044": {
            "id": "504989506044", "source_id": "162200666",
            "bundleId": "504989506044", "acr": "OSF",
        }}}
        self.stack = (
            mock.patch.object(srv, "_build_context", return_value=ctx),
            mock.patch.object(srv.upgrade_finder, "build_rolimons_pool",
                              return_value=self.pool),
            mock.patch.object(srv, "_routility_service", return_value=mock.Mock(
                catalog=mock.Mock(return_value=catalog))),
            mock.patch.object(srv.ccid_gate, "_load_images_cache", return_value={}),
            mock.patch.object(srv, "_item_badge_snapshot", return_value={"items": {}}),
        )
        for patcher in self.stack:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_explicit_bundle_mapping_is_searchable_and_lookup_keeps_canonical_id(self):
        search = self.client.get("/api/catalog/search?q=OSF").get_json()["rows"]
        lookup = self.client.post("/api/catalog/lookup",
                                  json={"ids": [504989506044]}).get_json()["rows"]
        self.assertEqual([row["id"] for row in search], [504989506044])
        self.assertEqual(search[0]["search_aliases"], ["osf"])
        self.assertEqual(lookup[0]["id"], 504989506044)
        self.assertEqual(lookup[0]["is_bundle"], True)

    def test_bundle_does_not_inherit_mismatched_or_name_only_acronym(self):
        service = srv._routility_service()
        for items in (
            {"504989506044": {"id": "504989506044", "source_id": "162200666",
                              "bundleId": "999", "acr": "OSF"}},
            {"162200666": {"id": "162200666", "acr": "OSF",
                           "name": "Orange Starface"}},
        ):
            service.catalog.return_value = {"items": items}
            rows = self.client.get("/api/catalog/search?q=OSF").get_json()["rows"]
            self.assertEqual(rows, [])

    def test_local_recipe_matcher_accepts_bundle_alias_and_rejects_asset_alias(self):
        from pathlib import Path
        source = (Path(__file__).resolve().parents[1] /
                  "webui/templates/index.html").read_text(encoding="utf-8")
        function = re.search(r"(?m)^function esc\(.*$", source).group(0) + "\n"
        function += re.search(r"function reviewInventoryIndex\(\)\{.*?\n\}", source, re.S).group(0) + "\n"
        function += re.search(r"function reviewSearchAliases\(.*?\n\}", source, re.S).group(0)
        script = r"""
const row={id:"row",textContent:"Fixture",querySelector:()=>null,style:{},
 classList:{contains:c=>c==="trade-row"}};
const elements={reviewSearch:{value:"osf"},reviewList:{children:[row]},
  reviewNoMatch:{style:{},remove(){}},reviewCount:{}};
const $=id=>elements[id],emptyState=()=>"";
const state={inv:[],results:[{path:"custom",payload:{require:{"504989506044":1}}}],
  pricingCatalog:{}};
const customCache={"504989506044":{is_bundle:true}};
""" + function + r"""
const output=[];
for(const source of [
  {id:"504989506044",bundleId:"504989506044",acr:"OSF"},
  {id:"504989506044",bundleId:"999",acr:"OSF"},
  {id:"162200666",acr:"OSF"}]){
  state.pricingCatalog["504989506044"]=source;
  const aliases=reviewSearchAliases(state.results[0],reviewInventoryIndex());output.push(aliases.join(' ').toLowerCase().includes('osf')?'':'none');
}
console.log(JSON.stringify(output));
"""
        output = subprocess.run(["node", "-e", script], capture_output=True,
                                text=True, check=True, timeout=10)
        self.assertEqual(json.loads(output.stdout), ["", "none", "none"])


if __name__ == "__main__":
    unittest.main()
