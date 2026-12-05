"""Send-side UX regressions (approved UX-5,6,8,11,16,17,18,20,21,22,23)."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests.test_wizard_ux import _read, _script
from tests.test_review_labels import _extract_fn as _fn

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "webui", "templates", "index.html")
NODE = shutil.which("node")


def _fn_async(src, name):
    fn = _fn(src, name)
    if re.search(r"async\s+function\s+%s\b" % re.escape(name), src) \
            and not fn.lstrip().startswith("async"):
        fn = "async " + fn
    return fn


class SendUxStaticTest(unittest.TestCase):
    def setUp(self):
        self.t = _read(TEMPLATE)
        self.css = self.t[self.t.index("<style>") + len("<style>"):self.t.index("</style>")]

    def test_accessible_names(self):
        tag = re.search(r'<input id="reviewSearch"[^>]*>', self.t).group(0)
        self.assertIn('aria-label="Search trades"', tag)
        self.assertIn('placeholder="Search trades…"', tag)
        cells = _read(os.path.join(HERE, "..", "webui", "static", "review-cells.js"))
        self.assertIn('aria-label', cells)
        self.assertIn("Review trade actions", cells)
        self.assertIn('role="menuitem" data-action="remove"', cells)

    def test_control_groups_and_handlers(self):
        order = ['aria-label="Run limits"', 'id="capInput"',
                 'id="recipientTopCount"', 'aria-label="History and exports"',
                 'onclick="exportDrops()"', 'onclick="clearSentTrades()"', 'id="capFromFile"',
                 'class="viewtoggle"', 'id="sendStatus"', 'id="cardsView"',
                 'class="nav send-footer"', 'id="startBtn"', 'id="stopBtn"']
        pos, prev = [], self.t.index('id="v4"')
        for needle in order:
            prev = self.t.index(needle, prev)
            pos.append(prev)
        self.assertEqual(sorted(pos), pos)
        self.assertIn('role="group" aria-label="Run limits"', self.t)
        self.assertIn('role="group" aria-label="History and exports"', self.t)
        for h in ('onclick="startSend()"', 'onclick="stopSend()"',
                  'onchange="pushCapCfg()"', 'onclick="exportDrops()"',
                  'onclick="clearSentTrades()"'):
            self.assertIn(h, self.t)

    def test_warning_copy_dispatch_and_labels(self):
        self.assertIn("Start sending now (skip waits)", self.t)
        self.assertNotIn("Start anyway", self.t)
        self.assertIn("saves a trade limit of", self.t)
        self.assertIn("Wait it out keeps both waits", self.t)
        self.assertIn("Wait it out keeps waiting", self.t)
        self.assertIn("skips that hold wait", self.t)
        for a in ("'cancel'", "'wait'", "'proceed'"):
            self.assertIn("answerWarning(%s)" % a, self.t)
        self.assertIn('onclick="capFitAnswer()"', self.t)
        self.assertIn('dim:"Not sent"', self.t)

    def test_maker_wiring_and_users_copy(self):
        self.assertIn('oninput="renderCustomTotals();robuxCheck()"', self.t)
        req = re.search(r'<input type="text" id="cReqRobux"[^>]*>', self.t).group(0)
        self.assertIn('oninput="renderCustomTotals()"', req)
        self.assertIn("Offered Robux is more than half the offered RAP (", self.t)
        self.assertIn('emptyState("No matching users")', self.t)
        self.assertNotIn("This read-only view", self.t)

    def test_theme_tokens(self):
        light = re.search(r'\[data-theme="light"\] \{(.*?)\n    \}', self.css, re.S).group(1)
        dark = re.search(r':root, \[data-theme="dark"\] \{(.*?)\n    \}', self.css, re.S).group(1)
        self.assertIn("--fill:var(--accent2)", light)
        self.assertIn("--accent2:#1e74d6", light)
        self.assertIn("--ok:#1f7a37", light)
        self.assertIn("--fill:#1470c9", dark)


PREAMBLE = r'''
globalThis.StableDOM ||= {render:(host,html)=>(host.innerHTML=html)};
"use strict";
const ICONS = {check:"c", rotate:"r", x:"x", gift:"g", plus:"+"};
function emptyState(t, m, action=""){ return "<EMPTY:"+t+"|"+m+">"+action; }
function imgWarm(){}
function syncQuickSettings(){}
function toast(){}
let customOffer = [], customReq = [], customFocusSide = null, customLocked = false;
let customCache = {}, customArmed = null;
let usersPreviewCache = null, usersPreviewRequest = 0, usersPreviewKey = null;
let sendView = "users", sendRunning = false;
let warnShown = false, warnCapFit = null, quickCfg = null;
let logPin = null;
const state = {queue:[], inv:[], results:[], jobsSig:null, logSig:null, pollTimer:null, itemBadgeMap:{}};
class El {
  constructor(id){
    this.id = id; this._html = ""; this.textContent = ""; this.value = "";
    this.checked = false; this.style = {}; this.dataset = {};
    const s = new Set();
    this.classList = {
      add: c => s.add(c), remove: c => s.delete(c),
      toggle: (c,f) => { if(f===undefined) f = !s.has(c); if(f) s.add(c); else s.delete(c); return f; },
      contains: c => s.has(c)
    };
  }
  setAttribute(k,v){this[k]=v;}
  set innerHTML(v){ this._html = String(v); }
  get innerHTML(){ return this._html; }
  querySelector(){ return {focus(){}}; }
}
const els = {};
function $(id){ if(!els[id]) els[id] = new El(id); return els[id]; }
let RESP = {}, RESP_OK = true, RESP_STATUS = 400;
const fetchCalls = [];
async function fetch(u, o){
  fetchCalls.push([u, o && o.body ? JSON.parse(o.body) : null]);
  return {ok: RESP_OK, status: RESP_OK ? 200 : RESP_STATUS, json: async () => RESP};
}
const document = {querySelector(){return null}, querySelectorAll(){return []}};
const window = {addEventListener(){}};
const localStorage = {getItem(){return null}};
'''

CONSTS = ["ST_LABEL", "PHASE_TEXT"]
FUNCTIONS = ["esc", "fmt", "fmtNum", "robuxAmountHTML", "img", "customEntry", "customSlotHTML",
             "customTotals", "customOfferRap", "robuxCheck", "renderCustomTotals",
             "renderCustomTrade", "renderJobs", "fmtWait", "renderWarning",
             "capFitAnswer", "answerWarning", "setSendStatus",
              "displayValue", "qtyVal", "itemBadgesFor", "uitemsHtml",
              "loadUsersPreview", "renderUsersPreview"]

ASSERTS = r'''
const assert = require("assert");

customCache = {"11":{id:"11",name:'<b>Evil "Co"</b>',value:10,rap:20,image_url:""},
               "22":{id:"22",name:"",value:1,rap:2,image_url:"http://cdn/x.png"}};
customOffer = ["11","22","11",null]; customReq = ["22"];
renderCustomTrade();
const offer = $("cOfferSlots").innerHTML, req = $("cReqSlots").innerHTML;
assert.strictEqual((offer.match(/class="slot"/g)||[]).length, 3);
assert.strictEqual((offer.match(/class="slot empty"/g)||[]).length, 1);
assert(offer.includes("&lt;b&gt;Evil &quot;Co&quot;&lt;/b&gt;") && !offer.includes("<b>Evil"));
assert(offer.includes("ID:22") && offer.includes("customRemove("));
assert.strictEqual((req.match(/class="slot"/g)||[]).length, 1);

customCache = {"11":{id:"11",name:"A",value:100,rap:200,image_url:""}};
customOffer = ["11","11",null]; customReq = ["11"];
const readT = (ro,rr) => { $("cRobux").value=ro; $("cReqRobux").value=rr;
  renderCustomTotals(); return [$("cOfferTotals").innerHTML, $("cReqTotals").innerHTML]; };
assert.deepStrictEqual(readT("",""), ["Value 200 · RAP 400","Value 100 · RAP 200"]);
assert.deepStrictEqual(readT("0","0"), ["Value 200 · RAP 400","Value 100 · RAP 200"]);
assert.deepStrictEqual(readT("250","1000"),
  ["Value 200 · RAP 400 + " + robuxAmountHTML("250"),
   "Value 100 · RAP 200 + " + robuxAmountHTML("1,000")]);
assert.deepStrictEqual(readT("abc","-5"), ["Value 200 · RAP 400","Value 100 · RAP 200"]);
$("cRobux").value = "75"; renderCustomTrade();
assert.strictEqual($("cOfferTotals").innerHTML, "Value 200 · RAP 400 + " + robuxAmountHTML("75"));

RESP = {phase:"sending", sent:7, summary:"", modal:null, avatars:{}, report:[],
  cells:[{user_id:1,state:"active",username:"U1",oldest_days:5,trades:[
    {status:"queued",name:"TQ",desc:"dq"},
    {status:"sent",name:"T0",desc:"d0",detail:"",log_line:0},
    {status:"failed",name:"T5",desc:"d5",detail:"boom",log_line:5},
    {status:"dim",name:"TN",desc:"dn"},
    {status:"skipped",name:"TS",desc:"ds"},
    {status:"sent",name:"T9",desc:"d9"}]},
   {user_id:2,state:"queued",username:"U2",oldest_days:2,
    trades:[{status:"queued",name:"U2T",desc:"x"}]}]};
await renderJobs();
assert.strictEqual($("jobPhase").textContent,
  "Sending trades… · sent 7 trades · 2 candidate users");
const grid = $("cellsGrid").innerHTML;
assert.strictEqual((grid.match(/class="log-link"/g)||[]).length, 0);
assert(!grid.includes("Show in log"));
const tags = [...grid.matchAll(/<div class="trow"[^>]*>/g)].map(m=>m[0]);
const click = tags.filter(t=>t.includes('role="button"'));
const plain = tags.filter(t=>!t.includes('role="button"'));
assert.strictEqual(click.length, 0);
assert(plain.length >= 2);
assert(!grid.includes("jumpToLog("));
for(const tag of click){
  const n = Number(tag.match(/jumpToLog\((\d+)\)/)[1]);
  const kd = tag.match(/onkeydown="([^"]*)"/)[1], cl = tag.match(/onclick="([^"]*)"/)[1];
  assert(tag.includes('tabindex="0"'));
  let calls = [], pd = false;
  const jumpToLog = x => calls.push(x);
  let event = {key:"Enter", preventDefault(){pd=true}};
  eval(kd); assert.deepStrictEqual(calls,[n]); assert(pd);
  calls = []; pd = false; event = {key:" ", preventDefault(){pd=true}};
  eval(kd); assert.deepStrictEqual(calls,[n]); assert(pd);
  calls = []; pd = false; event = {key:"a", preventDefault(){pd=true}};
  eval(kd); assert.deepStrictEqual(calls,[]); assert(!pd);
  calls = []; eval(cl); assert.deepStrictEqual(calls,[n]);
}
for(const tag of plain)
  for(const a of ["tabindex","onkeydown","onclick","jumpToLog"])
    assert(!tag.includes(a));

RESP = {phase:"done", sent:7, summary:"Run complete", cells:[], modal:null,
        report:[{sent:7,failed:1,skipped:2}]};
state.jobsSig = null; await renderJobs();
assert.strictEqual($("jobPhase").textContent, "Run complete");
assert.strictEqual($("runReport").innerHTML, "Sent 7 trades · 1 failed · 2 skipped");
state.jobsSig = null; RESP = {phase:"searching", cells:[]};
await renderJobs();
assert.strictEqual($("jobPhase").textContent, "Finding candidate owners…");

assert.strictEqual(ST_LABEL.dim, "Not sent");
assert.strictEqual(ST_LABEL.failed, "Failed");
assert.strictEqual(ST_LABEL.skipped, "Skipped");

renderWarning({modal:{kind:"startup",hold_wait_min:95,cap_wait_min:30,cap_fit:5,can_wait:true}});
let body = $("warnBody").innerHTML;
assert(body.includes("Hold wait: 1h 35m") && body.includes("24h trade cap wait: 30m"));
assert(body.includes("larger of the two") && body.includes("cap still applies"));
assert(body.includes("Wait it out keeps both waits") && body.includes("Start sending now skips both waits"));
assert(body.includes("Send up to 5 saves a trade limit of 5 and keeps the hold wait"));
assert.strictEqual($("warnCapBtn").textContent, "Send up to 5 when holds clear");
renderWarning({modal:{kind:"startup",hold_wait_min:0,cap_wait_min:30,cap_fit:null,can_wait:true}});
assert(!$("warnBody").innerHTML.includes("Send up to"));
assert.strictEqual($("warnCapBtn").style.display, "none");
renderWarning({modal:{kind:"held",can_wait:true}});
body = $("warnBody").innerHTML;
assert(body.includes("Wait it out keeps waiting") && body.includes("Start sending now skips that hold wait"));

warnCapFit = 5; fetchCalls.length = 0;
await capFitAnswer();
assert.deepStrictEqual(fetchCalls,
  [["/api/config",{trading_limits:{max_trades_sent:5}}],
   ["/api/send/hold-warning",{answer:"cap_fit"}]]);
fetchCalls.length = 0;
await answerWarning("proceed"); await answerWarning("wait"); await answerWarning("cancel");
assert.deepStrictEqual(fetchCalls.map(c=>c[1].answer), ["proceed","wait","cancel"]);

RESP_OK = false; RESP = {error:"no preview", preview:[]}; usersPreviewCache = null;
await loadUsersPreview();
assert($("usersView").innerHTML.includes("No users yet"));
assert.strictEqual($("sendStatus").textContent, "");
sendRunning = true;
await loadUsersPreview();
assert($("usersView").innerHTML.includes("Finding users"));
sendRunning = false;
renderUsersPreview({preview:[]});
assert($("usersView").innerHTML.includes("No matching users"));
RESP_STATUS = 500;
await loadUsersPreview();
assert($("usersView").innerHTML.includes("Could not load users"));
assert($("usersView").innerHTML.includes("Retry"));
state.itemBadgeMap={"101":["projected"]};
renderUsersPreview({preview:[{user_id:1,username:"Fixture",rank:1,oldest_days:2,trades:[{
  type:"Trade",offer:[{id:"101",name:"Flagged",qty:1,value:100,image:""}],
  required:[{id:"202",name:"Plain",qty:1,value:50,image:""}],offering_robux:25,required_robux:0}]}]});
assert($("usersView").innerHTML.includes('data-badge="projected"'));
assert($("usersView").innerHTML.includes(robuxAmountHTML("25")));
assert.strictEqual($("sendStatus").textContent, "1 priority user");
renderUsersPreview({preview:Array.from({length:100}, (_, i)=>({rank:i+1, username:"Fixture"})),
                    preview_truncated:true});
assert.strictEqual($("sendStatus").textContent, "Showing first 100 priority users");

console.log("send-ux node checks OK");
'''


@unittest.skipUnless(NODE, "node is required to run the extracted send JS")
class SendJsTest(unittest.TestCase):
    def test_users_preview_replaces_older_badge_snapshot(self):
        src = _script()
        names = ("esc", "fmtNum", "displayValue", "qtyVal", "itemBadgesFor",
                 "uitemsHtml", "renderUsersPreview", "setSendStatus", "loadUsersPreview")
        funcs = "\n".join(_fn_async(src, name) for name in names)
        module = os.path.abspath(os.path.join(HERE, "..", "webui", "static", "item-badges.js"))
        driver = PREAMBLE + "\nconst ItemBadges=require(%r);\n" % module + funcs + r"""
const assert=require('node:assert/strict');
state.itemBadgeMap={'101':[]};
RESP={item_badges:{'101':['projected']},preview:[{rank:1,username:'Fixture',oldest_days:1,
  trades:[{type:'Trade',offer:[{id:'101',name:'Flagged',qty:1,value:100,image:''}],
  required:[],offering_robux:0,required_robux:0}]}]};
(async()=>{
  await loadUsersPreview(true);
  assert.deepEqual(state.itemBadgeMap,{'101':['projected']});
  assert.match($('usersView').innerHTML,/data-badge="projected"/);
})().catch(e=>{console.error(e);process.exit(1)});
"""
        result = subprocess.run([NODE, "-e", driver], capture_output=True, text=True,
                               timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_users_preview_flags_remain_item_specific_with_robux(self):
        src = _script()
        names = ("esc", "fmt", "fmtNum", "robuxAmountHTML", "displayValue", "qtyVal", "itemBadgesFor",
                 "uitemsHtml", "renderUsersPreview")
        funcs = "\n".join(_fn(src, name) for name in names)
        module = os.path.abspath(os.path.join(HERE, "..", "webui", "static", "item-badges.js"))
        driver = PREAMBLE + "\nconst ItemBadges=require(%r);\n" % module + funcs + r"""
function setSendStatus(){}
state.itemBadgeMap={"101":["projected"]};
renderUsersPreview({preview:[{username:"Fixture",rank:1,oldest_days:2,trades:[{
  type:"Trade",offer:[{id:"101",name:"Flagged",qty:1,value:100,image:""}],
  required:[{id:"202",name:"Plain",qty:1,value:50,image:""}],offering_robux:25,required_robux:0}]}]});
const html=$("usersView").innerHTML;
if(!html.includes('data-badge="projected"') || !html.includes('alt="Robux">25</span>') || html.includes("25 R$")) throw Error(html);
"""
        result = subprocess.run([NODE, "-e", driver], capture_output=True, text=True,
                               timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_real_helpers(self):
        src = _script()
        parts = [PREAMBLE]
        parts.append("const ItemBadges=require(%r);" % os.path.abspath(
            os.path.join(HERE, "..", "webui", "static", "item-badges.js")))
        for n in CONSTS:
            m = re.search(r"const %s = \{[^}]*\};" % re.escape(n), src)
            parts.append(m.group(0))
        for n in ["itemBadgesFor", "customHeldCount", *FUNCTIONS]:
            parts.append(_fn_async(src, n))
        driver = "\n".join(parts) + "\n(async()=>{\n" + ASSERTS + \
                 "\n})().catch(e=>{console.error(e);process.exit(1)});\n"
        fd, path = tempfile.mkstemp(suffix=".js", prefix="ua_send_")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(driver)
            r = subprocess.run([NODE, path], capture_output=True, timeout=30)
            stderr = r.stderr.decode("utf-8", "replace")
            self.assertEqual(0, r.returncode, stderr)
            self.assertIn("send-ux node checks OK",
                          r.stdout.decode("utf-8", "replace"))
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
