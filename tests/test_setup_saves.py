"""Tests for setup save files (data\saves CRUD routes)."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from core import state
from webui import server as srv

NODE = shutil.which("node")
TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "..", "webui", "templates", "index.html")

_SETUP_KEYS = {"version", "created", "pricing_inputs",
               "display_value_basis", "active_generation_basis"}

_COMPAT_NOTICE = ("Unsupported legacy setup fields were ignored. "
                  "Session exclusions and hold choices are never restored.")


def _fn_source(src, signature):
    start = src.index(signature)
    return src[start:src.index("\n}", start) + 2]


_JS_HARNESS = r"""
const calls = [];
const els = {};
function $(id){
  if(!els[id]) els[id] = {value:"", textContent:"", innerHTML:"",
      options:[], classList:{add(){}, remove(){}}};
  return els[id];
}
var state = {inv:[], wantUpgrades:false};
var comboTargets = {2:"",3:"",4:""};
var comboTargetsByItem = {};
var saveMode = "save";
var renameSrc = "";
const queue = [];
const confirmCalls = [];
const notesPreRegen = [];
function fetch(url, opts){
  calls.push({url:url, opts:opts||null});
  return Promise.resolve(queue.shift() || {ok:true, json:()=>Promise.resolve({})});
}
const askOk = () => Promise.resolve(true);
const appConfirm = (msg) => { confirmCalls.push(msg); return Promise.resolve("apply"); };
const clearTargets = () => {};
const closeLoadModal = () => {};
const closeSaveModal = () => {};
const openLoadModal = () => {};
const renderInv = () => {};
const renderCards = () => {};
const setUpgradeBasis = basis => { state.upgradeBasis=basis; $("upgradeBasis").value=basis; };
const setComboBasis = basis => { state.comboBasis=basis; };
const show = () => {};
const autoGenerate = () => { notesPreRegen.push($("comboNote").textContent);
  $("comboNote").textContent = "regenerated"; return Promise.resolve(); };
const toast = () => {};
"""

_JS_DRIVER = r"""
const out = {};
(async () => {
  state.inv = [
    {asset_id:50, value_typed:"12", selected:true, upgrade_excluded:true, hard_excluded:true, is_on_hold:false, ccid:"cc-1"},
    {asset_id:60, value_typed:"", selected:false, upgrade_excluded:false, hard_excluded:false, is_on_hold:true, ccid:"cc-2"}];
  comboTargets = {2:"a",3:"b",4:"c"};
  comboTargetsByItem = {"50":{2:"x"}};
  state.wantUpgrades = true;
  Object.assign(state.pricing.inputs.rolimons_value,{selected:['50'],combo_targets:{...comboTargets},combo_targets_by_item:{...comboTargetsByItem},ran_upgrades:true});
  $("saveNameInput").value = "slot 1";
  queue.push({ok:true, json:()=>Promise.resolve({ok:true})});
  calls.length = 0;
  await confirmSaveModal();
  const sc = calls.filter(c => c.url === "/api/saves");
  out.saveCalls = sc.length;
  out.saveBody = sc.length ? JSON.parse(sc[0].opts.body) : null;

  $("saveSel").value = "legacy";
  queue.push({ok:true, json:()=>Promise.resolve({
    version:2, created:111, assets:{"50":"77","60":"3"},
    combo_targets:{2:"k",3:"",4:""}, combo_targets_by_item:{"60":{3:"q"}},
    selected:["60"], ran_upgrades:true,
    upgrade_excluded:["cc-2"], session_hard_ccids:["cc-1"],
    compatibility_notice:"Unsupported legacy setup fields were ignored. Session exclusions and hold choices are never restored."})});
  calls.length = 0;
  out.flagsBefore = state.inv.map(i => [!!i.upgrade_excluded, !!i.hard_excluded, !!i.is_on_hold]);
  await applySave();
  out.legacyGateCalls = calls.filter(c => c.url.indexOf("/api/gate") === 0).map(c => c.url);
  out.legacyPosts = calls.filter(c => c.opts && c.opts.method === "POST").map(c => c.url);
  out.legacyFlagsAfter = state.inv.map(i => [!!i.upgrade_excluded, !!i.hard_excluded, !!i.is_on_hold]);
  out.legacyInv = state.inv.map(i => ({a:i.asset_id, v:i.value_typed, s:!!i.selected}));
  out.legacyTargets = comboTargets;
  out.legacyTargetsByItem = comboTargetsByItem;
  out.legacyWantUpgrades = state.wantUpgrades;
  out.legacyConfirms = confirmCalls.slice();
  out.legacyNotePre = notesPreRegen[0];
  out.legacyNote = $("comboNote").textContent;

  queue.push({ok:true, json:()=>Promise.resolve({
    version:5, created:222, assets:{"50":"9"},
    selected:["50"], ran_upgrades:false})});
  calls.length = 0;
  await applySave();
  out.currentPosts = calls.filter(c => c.opts && c.opts.method === "POST").map(c => c.url);
  out.currentConfirms = confirmCalls.slice();
  out.currentNotePre = notesPreRegen[1];
  out.currentNote = $("comboNote").textContent;
  out.currentWantUpgrades = state.wantUpgrades;
  out.currentInv = state.inv.map(i => ({a:i.asset_id, v:i.value_typed, s:!!i.selected}));
  console.log("RESULT::" + JSON.stringify(out));
})().catch(e => console.log("RESULT::" + JSON.stringify({error:String(e && e.stack || e)})));
"""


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

    def test_all_setup_fields_round_trip(self):
        payload = {"version": 5, "created": 1700000000000,
                   "assets": {"1": "50", "2": "75"},
                   "combo_targets": {"2": "a", "3": "", "4": "c"},
                   "combo_targets_by_item": {"1": {"2": "x"}},
                   "selected": ["1", "2"], "ran_upgrades": True, "generated": 4}
        self.client.post("/api/saves", json={"name": "full", "data": payload})
        data = self.client.get("/api/saves/full").get_json()
        self.assertEqual(data, payload)

    def test_injected_session_fields_never_saved_or_returned(self):
        injected = {"upgrade_excluded": ["cc-1"], "session_hard_ccids": ["cc-2"],
                    "session_upgrade_ccids": ["cc-3"],
                    "session_hold_included": ["cc-4"],
                    "session_upgrade_hold_included": ["cc-5"],
                    "hard_excluded": ["cc-6"], "is_on_hold": True,
                    "compatibility_notice": "x", "mystery": 42}
        payload = {"assets": {"1": "1"}, "version": 5, "created": 9, **injected}
        r = self.client.post("/api/saves", json={"name": "bad", "data": payload})
        self.assertEqual(r.status_code, 200)
        path = os.path.join(self._tmp, "saves", "bad.json")
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        self.assertEqual(set(raw), {"version", "created", "assets"})
        data = self.client.get("/api/saves/bad").get_json()
        self.assertEqual(data, {"version": 5, "created": 9, "assets": {"1": "1"}})

    def test_legacy_save_filtered_on_get_without_rewrite(self):
        d = state.store_path("saves")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "legacy.json")
        legacy = {"version": 2, "created": 1, "assets": {"9": "12"},
                  "generated": 2, "upgrade_excluded": ["cc-9"],
                  "session_hard_ccids": ["cc-1"], "stale": [1, 2]}
        raw_bytes = json.dumps(legacy, indent=2).encode("utf-8")
        with open(path, "wb") as fh:
            fh.write(raw_bytes)
        state.clear_session_exclusions()
        self.addCleanup(state.clear_session_exclusions)
        state.session_hard_ccids.add("hard-1")
        state.session_upgrade_ccids.add("up-1")
        state.session_hold_included.add("hi-1")
        state.session_upgrade_hold_included.add("uhi-1")

        data = self.client.get("/api/saves/legacy").get_json()
        self.assertEqual(data["compatibility_notice"], _COMPAT_NOTICE)
        self.assertEqual(data["assets"], {"9": "12"})
        self.assertEqual(data["generated"], 2)
        for k in ("upgrade_excluded", "session_hard_ccids", "stale"):
            self.assertNotIn(k, data)
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), raw_bytes)
        self.client.post("/api/saves", json={"name": "resaved", "data": data})
        resaved = self.client.get("/api/saves/resaved").get_json()
        self.assertEqual(set(resaved),
                         {"version", "created", "assets", "generated"})
        self.assertEqual(state.session_hard_ccids, {"hard-1"})
        self.assertEqual(state.session_upgrade_ccids, {"up-1"})
        self.assertEqual(state.session_hold_included, {"hi-1"})
        self.assertEqual(state.session_upgrade_hold_included, {"uhi-1"})

    def test_legacy_non_dict_save_is_not_found(self):
        d = state.store_path("saves")
        os.makedirs(d, exist_ok=True)
        for name, blob in (("ccids", b'["cc-1", "cc-2"]'),
                           ("scalar", b'"cc-9"')):
            path = os.path.join(d, name + ".json")
            with open(path, "wb") as fh:
                fh.write(blob)
            r = self.client.get(f"/api/saves/{name}")
            self.assertEqual(r.status_code, 404)
            self.assertEqual(r.get_json(), {"error": "save not found"})
            with open(path, "rb") as fh:
                self.assertEqual(fh.read(), blob)

    @unittest.skipUnless(NODE, "node is required to execute the extracted UI functions")
    def test_save_apply_never_touch_session_state(self):
        with open(TEMPLATE, encoding="utf-8") as fh:
            src = fh.read()
        module = os.path.abspath(os.path.join(os.path.dirname(__file__), "..",
                                             "webui", "static", "pricing-state.js"))
        js = (_JS_HARNESS
              + "\nconst PricingState=require(%s); const PRICING_BASES=%s;\n" %
              (json.dumps(module), json.dumps(["rolimons_value", "routility_value", "routility_usd"]))
              + "state.pricing=PricingState.create(); state.comboBasis='rolimons_value'; "
                "state.upgradeBasis='rolimons_value'; state.displayValueBasis='rolimons_value';\n"
              + "let comboDrafts={},genBusy=false;\n"
              + _fn_source(src, "async function confirmSaveModal()") + "\n"
              + _fn_source(src, "async function applySave()") + "\n"
              + _JS_DRIVER)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                         encoding="utf-8") as fh:
            fh.write(js)
            path = fh.name
        self.addCleanup(os.unlink, path)
        proc = subprocess.run([NODE, path], capture_output=True, text=True)
        line = next((l for l in proc.stdout.splitlines()
                     if l.startswith("RESULT::")), None)
        self.assertIsNotNone(line, proc.stderr + proc.stdout)
        res = json.loads(line[len("RESULT::"):])
        self.assertNotIn("error", res, res.get("error"))

        with self.subTest(case="save payload"):
            self.assertEqual(res["saveCalls"], 1)
            body = res["saveBody"]
            self.assertEqual(body["name"], "slot 1")
            self.assertLessEqual(set(body["data"]), _SETUP_KEYS)
            inputs=body["data"]["pricing_inputs"]["rolimons_value"]
            self.assertEqual(inputs["overrides"], {"50": "12"})
            self.assertEqual(inputs["selected"], ["50"])
            self.assertEqual(inputs["combo_targets"], {"2":"a","3":"b","4":"c"})
            self.assertEqual(inputs["combo_targets_by_item"], {"50":{"2":"x"}})
            self.assertTrue(inputs["ran_upgrades"])
            self.assertEqual(body["data"]["pricing_inputs"]["routility_usd"]["usd_options"],
                             {"include_valued":False,"include_unvalued":False})
            self.assertNotIn("cc-", json.dumps(body))

        with self.subTest(case="legacy apply"):
            self.assertEqual(res["legacyGateCalls"], [])
            self.assertEqual(res["legacyPosts"], [])
            self.assertEqual(res["legacyFlagsAfter"], res["flagsBefore"])
            self.assertEqual(res["legacyInv"],
                             [{"a": 50, "v": "77", "s": False},
                              {"a": 60, "v": "3", "s": True}])
            self.assertEqual(res["legacyTargets"], {"2": "k", "3": "", "4": ""})
            self.assertEqual(res["legacyTargetsByItem"], {"60": {"3": "q"}})
            self.assertIs(res["legacyWantUpgrades"], True)
            self.assertEqual(res["legacyConfirms"], [_COMPAT_NOTICE])
            self.assertIn(_COMPAT_NOTICE, res["legacyNotePre"])
            self.assertNotIn("blacklist", res["legacyNotePre"])
            self.assertEqual(res["legacyNote"], "regenerated")

        with self.subTest(case="current apply"):
            self.assertEqual(res["currentPosts"], [])
            self.assertEqual(res["currentConfirms"], [_COMPAT_NOTICE])
            self.assertNotIn(_COMPAT_NOTICE, res["currentNotePre"])
            self.assertNotIn("blacklist", res["currentNotePre"])
            self.assertEqual(res["currentNote"], "regenerated")
            self.assertIs(res["currentWantUpgrades"], False)
            self.assertEqual(res["currentInv"],
                             [{"a": 50, "v": "9", "s": True},
                              {"a": 60, "v": "3", "s": False}])


if __name__ == "__main__":
    unittest.main()
