"""Wizard UX regressions (UW-3, UW-5, UW-9, UW-19, UW-20)."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "webui", "templates", "index.html")
NODE = shutil.which("node")


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _script():
    blocks = re.findall(r"<script>(.*?)</script>", _read(TEMPLATE), re.S)
    return max(blocks, key=len)


def _fn(src, name):
    start = re.search(r"(?:async\s+)?function\s+%s\s*\(" % re.escape(name), src).start()
    depth = 0
    for i in range(src.index("{", start), len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
    raise AssertionError("could not extract function %s" % name)


PREAMBLE = r'''
"use strict";
const STEPS = ["Downgrade","Upgrade","Review","Send"];
const ICONS = {check:"c", rotate:"r", x:"x", gift:"g"};
const iclockSVG = "";
const BASIS_LABELS={rolimons_value:'Rolimons Value',routility_value:'Routility Value',routility_usd:'USD'};
const CSS = {escape: s => String(s).replace(/[^a-zA-Z0-9_-]/g, "\\$&")};
function emptyState(){ return "<EMPTY>"; }
function toast(){}
function noteCombo(){}
let pendingAsset = null;
let comboView = false;
let comboDrafts = {};
let quickCfg=null;
let comboTargets = {2:"",3:"",4:""};
let comboTargetsByItem = {};
const state = {inv:[], results:[], itemBadgeMap:{}};

let invInputCache = null;
class El {
  constructor(id){
    this.id = id; this._html = ""; this.textContent = ""; this.value = "";
    this.checked = false; this.style = {}; this.dataset = {}; this.readonly = false;
    const s = new Set();
    this.classList = {
      add: c => s.add(c), remove: c => s.delete(c),
      toggle: (c,f) => { if(f===undefined) f = !s.has(c); if(f) s.add(c); else s.delete(c); return f; },
      contains: c => s.has(c)
    };
  }
  set innerHTML(v){ this._html = String(v); if(this.id === "invBody") invInputCache = null; }
  get innerHTML(){ return this._html; }
}
const els = {};
function $(id){ if(!els[id]) els[id] = new El(id); return els[id]; }
function invInputs(){
  if(invInputCache) return invInputCache;
  const out = [];
  const re = /<input\b[^>]*>/g;
  let m;
  while((m = re.exec($("invBody").innerHTML))){
    const tag = m[0];
    if(!/class="val/.test(tag)) continue;
    const el = new El("input");
    const am = /data-asset="([^"]*)"/.exec(tag);
    const vm = /value="([^"]*)"/.exec(tag);
    el.dataset.asset = am ? am[1] : "";
    el.value = vm ? vm[1] : "";
    el.readonly = /readonly/.test(tag);
    out.push(el);
  }
  invInputCache = out;
  return out;
}
const document = {
  querySelectorAll(sel){
    const list = invInputs();
    const m = /data-asset="([^"]*)"/.exec(sel);
    if(!m) return list;
    const want = m[1].replace(/\\/g, "");
    return list.filter(i => i.dataset.asset === want);
  }
};
const window = {addEventListener(){}};
'''

FUNCTIONS = ["esc", "fmt", "displayValue", "itemBadgesFor", "renderSteps", "revealActiveStep", "renderInv",
             "overrideSync", "validComboTarget", "comboTargetsFor", "configuredComboBases",
             "collectComboPlans", "providerIndicatorsHTML", "renderComboIndicators", "updateUsdExtraOptions",
             "stashComboDraft", "toggleSel", "clearTargets", "closeTargets",
             "showTargets", "comboFor", "renderRobuxHint"]

SCENARIOS = r'''
function mkItem(idx, asset, over){
  return Object.assign({idx, asset_id:asset, name:"Item"+idx, acronym:"",
    rap:100*(idx+1), value:500, ccid:"cc"+idx, serial_number:idx+1,
    is_on_hold:false, upgrade_excluded:false, hard_excluded:false,
    image_url:"", value_typed:"", selected:false}, over || {});
}
const scenarios = {
  inv_rows(){
    state.inv = [
      mkItem(0,"A",{upgrade_excluded:true}), mkItem(1,"A"), mkItem(2,"A"),
      mkItem(3,"B",{upgrade_excluded:true}), mkItem(4,"B",{upgrade_excluded:true})
    ];
    renderInv();
    return $("invBody").innerHTML.split("</tr>").slice(0,-1).map(r => ({
      input: (r.match(/<input\b[^>]*>/) || [""])[0],
      hint: /<span class="hint">Shared override<\/span>/.test(r),
      xbtn: (r.match(/exclItem\((\d+)\)/) || [null,null])[1],
      excluded: /row-excluded/.test(r)
    }));
  },
  override_sync(){
    state.inv = [mkItem(0,"A",{upgrade_excluded:true}), mkItem(1,"A"), mkItem(2,"A")];
    renderInv();
    const list = document.querySelectorAll('#invBody input.val[data-asset="A"]');
    const editable = list.filter(i => !i.readonly);
    if(editable.length !== 1) return {error:"expected exactly one editable input, got "+editable.length};
    editable[0].value = "777";
    overrideSync(editable[0]);
    return {values:list.map(i => i.value), typed:state.inv.map(i => i.value_typed)};
  },
  select_left(){
    const nm = "<img src=x>";
    state.inv = [mkItem(0,"A",{name:nm,value:-1,rap:500}), mkItem(1,"A",{name:nm,value:-1,rap:500})];
    const card = new El("card");
    toggleSel("A", card);
    return {selected:state.inv.map(i => i.selected), cardSel:card.classList.contains("selected"),
      open:$("targetModal").classList.contains("open"), title:$("targetTitle").textContent,
      ctx:$("targetContext").textContent, pending:pendingAsset};
  },
  select_right(){
    const nm = "<b>Weird</b>";
    state.inv = [mkItem(0,"A",{name:nm,value:900,rap:250,selected:true}),
                 mkItem(1,"A",{name:nm,value:900,rap:250,selected:true})];
    PricingState.inputsFor(state.pricing,state.comboBasis).combo_targets_by_item["A"] = {2:"10",3:"",4:""};
    comboFor("A");
    return {open:$("targetModal").classList.contains("open"), title:$("targetTitle").textContent,
      ctx:$("targetContext").textContent, t2:$("t2").value, comboView};
  },
  cancel_keeps(){
    state.inv = [mkItem(0,"A"), mkItem(1,"A")];
    const card = new El("card");
    toggleSel("A", card);
    closeTargets();
    const afterLeft = state.inv.every(i => i.selected);
    for(const i of state.inv) i.selected = true;
    comboFor("A");
    closeTargets();
    return {afterLeft, afterRight:state.inv.every(i => i.selected),
      open:$("targetModal").classList.contains("open"), pending:pendingAsset, comboView};
  },
  robux(){
    const read = (b,g) => { $("upRobux").value = b; $("upRobuxGroup").value = g;
      renderRobuxHint();
      return {text:$("upRobuxHint").textContent, color:$("upRobuxHint").style.color}; };
    return [read("1100","100"), read("250","100"), read("50","100"), read("0","100"),
            read("200",""), read("-5","100"), read("1e999","100"),
            read("50","100"), read("1100","100")];
  },
  reveal(){
    const calls = [];
    const label = new El("label");
    label.scrollIntoView = o => calls.push(o);
    $("steps").querySelector = () => label;
    renderSteps(3);
    return {calls};
  }
};
const name = process.argv[2];
if(!scenarios[name]){ console.error("unknown scenario " + name); process.exit(2); }
console.log(JSON.stringify(scenarios[name]()));
'''


@unittest.skipUnless(NODE, "node is required to run the extracted wizard JS")
class WizardJsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = _script()
        fd, path = tempfile.mkstemp(suffix=".js")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(PREAMBLE)
            module = os.path.abspath(os.path.join(HERE, "..", "webui", "static", "pricing-state.js"))
            badges = os.path.abspath(os.path.join(HERE, "..", "webui", "static", "item-badges.js"))
            fh.write("\nconst PricingState=require(%s); const PRICING_BASES=%s;\n" %
             (json.dumps(module), json.dumps(["rolimons_value", "routility_value", "routility_usd"])))
            fh.write("const ItemBadges=require(%s);\n" % json.dumps(badges))
            fh.write("state.pricing=PricingState.create(); state.comboBasis='rolimons_value'; state.upgradeBasis='rolimons_value';\n")
            for n in FUNCTIONS:
                fh.write(_fn(src, n) + "\n")
            fh.write(SCENARIOS)
        cls.driver = path

    @classmethod
    def tearDownClass(cls):
        os.unlink(cls.driver)

    def run_scenario(self, name):
        out = subprocess.run([NODE, self.driver, name], capture_output=True, text=True)
        self.assertEqual(0, out.returncode, out.stderr)
        return json.loads(out.stdout)

    def test_first_excluded_copy_shifts_the_editable_override(self):
        rows = self.run_scenario("inv_rows")
        self.assertEqual(5, len(rows))
        tag = lambda r: rows[r]["input"]
        self.assertIn("disabled", tag(0))
        self.assertIn("readonly", tag(0))
        self.assertNotIn("readonly", tag(1))
        self.assertNotIn("disabled", tag(1))
        self.assertIn("readonly", tag(2))
        self.assertNotIn("disabled", tag(2))
        for r in (3, 4):
            self.assertIn("readonly", tag(r))
            self.assertIn("disabled", tag(r))
        for r in (0, 2, 3, 4):
            self.assertFalse(rows[r]["hint"], "duplicate override wording should stay out of the table")
            self.assertNotIn('title=', tag(r))
            self.assertIn('class="val', tag(r))
            self.assertIn("data-asset=", tag(r))
        self.assertFalse(rows[1]["hint"])
        self.assertEqual(["0", "1", "2", "3", "4"], [rows[r]["xbtn"] for r in range(5)])
        self.assertEqual([True, False, False, True, True], [rows[r]["excluded"] for r in range(5)])

    def test_override_sync_still_updates_every_copy(self):
        res = self.run_scenario("override_sync")
        self.assertNotIn("error", res)
        self.assertEqual(["777", "777", "777"], res["values"])
        self.assertEqual(["777", "777", "777"], res["typed"])

    def test_shared_override_caption_is_removed(self):
        self.assertNotIn('Shared override', _read(TEMPLATE))

    def test_left_click_opens_targets_with_item_context(self):
        res = self.run_scenario("select_left")
        self.assertEqual([False, False], res["selected"])
        self.assertFalse(res["cardSel"])
        self.assertTrue(res["open"])
        self.assertEqual("", res["ctx"])
        self.assertEqual("A", res["pending"])

    def test_right_click_reopens_targets_with_same_context(self):
        res = self.run_scenario("select_right")
        self.assertTrue(res["open"])
        self.assertEqual("", res["ctx"])
        self.assertEqual("10", res["t2"])
        self.assertTrue(res["comboView"])

    def test_cancel_preserves_prior_selection_on_both_paths(self):
        res = self.run_scenario("cancel_keeps")
        self.assertFalse(res["afterLeft"])
        self.assertTrue(res["afterRight"])
        self.assertFalse(res["open"])
        self.assertIsNone(res["pending"])
        self.assertFalse(res["comboView"])

    def test_robux_hint_counts_and_warning(self):
        cases = self.run_scenario("robux")
        full = " (capped at 50% of offered RAP)."
        self.assertEqual({"text": "Up to 11 groups of 100 R$" + full, "color": ""}, cases[0])
        self.assertEqual({"text": "Up to 2 groups of 100 R$" + full, "color": ""}, cases[1])
        self.assertEqual({"text": "Group size exceeds Robux offered - 0 R$ will be added",
                          "color": "var(--warn)"}, cases[2])
        self.assertEqual({"text": "Up to 0 groups of 100 R$" + full, "color": ""}, cases[3])
        self.assertEqual({"text": "Up to 2 groups of 100 R$" + full, "color": ""}, cases[4])
        self.assertEqual({"text": "", "color": ""}, cases[5])
        self.assertEqual({"text": "", "color": ""}, cases[6])
        self.assertEqual("var(--warn)", cases[7]["color"])
        self.assertEqual("", cases[8]["color"])

    def test_render_steps_reveals_the_active_label(self):
        res = self.run_scenario("reveal")
        self.assertEqual([{"block": "nearest", "inline": "nearest"}], res["calls"])


class WizardUxStaticTest(unittest.TestCase):
    def setUp(self):
        self.t = _read(TEMPLATE)
        self.css = self.t[self.t.index("<style>") + len("<style>"):self.t.index("</style>")]

    def test_step1_instructions_are_visible_copy(self):
        self.assertIn(
            '<div class="hint">Click an item card to set 2-, 3-, or 4-item '
            'downgrade target totals; right-click a selected card to edit its '
            'targets.</div>', self.t)

    def test_step2_tooltip_is_per_copy_per_session(self):
        self.assertIn(
            "Use the exclude button to leave a copy out of UPGRADE generation "
            "this session (this copy, this session only).", self.t)
        self.assertNotIn("all copies, this session only", self.t)

    def test_active_step_label_survives_the_880_collapse(self):
        m = re.search(r"@media\(max-width:880px\)\{(.*?)\}\s*\}", self.css, re.S)
        self.assertIsNotNone(m, "880px media block missing")
        self.assertIn(".step-label { display:none; }", m.group(1))
        self.assertIn(".step-tab.active .step-label { display:inline;", m.group(1))

    def test_reveal_active_step_wiring(self):
        body = _fn(_script(), "renderSteps")
        self.assertIn("revealActiveStep();", body)
        self.assertIn('window.addEventListener("resize", revealActiveStep)', _script())
        fn = _fn(_script(), "revealActiveStep")
        self.assertIn('querySelector(".active .step-label")', fn)
        self.assertIn('scrollIntoView({block:"nearest",inline:"nearest"})', fn)

    def test_step2_table_scrolls_inside_a_wrapper(self):
        self.assertRegex(
            self.t, r'<div style="overflow-x:auto">\s*<table class="inv"')

    def test_setrow_label_wraps_words(self):
        rule = re.search(r"\.setrow label \{([^}]*)\}", self.css)
        self.assertIn("overflow-wrap:break-word", rule.group(1))
        self.assertNotIn("word-break:break-all", self.css)

    def test_badges_use_theme_tokens(self):
        cbadge = re.search(r"^    \.cbadge \{([^}]*)\}", self.css, re.M).group(1)
        for token in ("filter:none", "background:var(--panel)", "color:var(--text)",
                      "border:1px solid var(--border)", "border-radius:var(--radius-xs)",
                      "padding:1px 5px"):
            self.assertIn(token, cbadge)
        self.assertNotIn("drop-shadow", self.css)
        self.assertIn("filter:none",
                      re.search(r"#customModal \.cbadge \{([^}]*)\}", self.css).group(1))
        for sel in (r"#customModal \.invcard \.qbadge \{([^}]*)\}",
                    r"#customModal \.qbadge \{([^}]*)\}"):
            self.assertIn("color:var(--on-fill)", re.search(sel, self.css).group(1))

    def test_target_modal_is_labelled_not_static(self):
        self.assertIn('aria-labelledby="targetTitle"', self.t)
        self.assertIn('<h3 id="targetTitle">Combo totals</h3>', self.t)
        self.assertNotIn('targetContext', self.t)
        for fid in ('t2', 't3', 't4'):
            self.assertRegex(self.t, r'<label for="%s">%s-item combo total</label>' %
                             (fid, fid[1]))

    def test_robux_hint_wiring(self):
        self.assertIn('<div class="hint" id="upRobuxHint" role="status"></div>', self.t)
        for fid in ("upRobux", "upRobuxGroup"):
            inp = re.search(r'<input id="%s"[^>]*>' % fid, self.t).group(0)
            self.assertIn('oninput="renderRobuxHint()"', inp)
            self.assertIn('onchange="pushUpgradeCfg()"', inp)
        for fn in ("syncQuickSettings", "pushUpgradeCfg"):
            self.assertIn("renderRobuxHint()", _fn(_script(), fn))
        self.assertIn("capped at 50% of offered RAP", _fn(_script(), "renderRobuxHint"))

    def test_dup_override_is_readonly_not_dimmed(self):
        body = _fn(_script(), "renderInv")
        self.assertNotIn("opacity:.55", body)
        self.assertNotIn("One override per item", body)
        self.assertIn("readonly", body)
        self.assertNotIn("Shared override", body)
        self.assertIn('override ${esc(BASIS_LABELS[state.upgradeBasis])}', body)


if __name__ == "__main__":
    unittest.main()
