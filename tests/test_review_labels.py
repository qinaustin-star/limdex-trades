"""BF-6/BF-8/BF-16 label regressions in webui/templates/index.html.

Static assertions pin the new labels/fields the server now sends; when Node
is available the REAL helper functions are extracted from the template and
executed, so the rendered review/preview strings are verified rather than
reimplemented here.
"""

import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "webui", "templates", "index.html")

_JS_FUNCS = ["esc", "fmt", "fmtNum", "countNames", "pctStr", "giveSourceLabel",
             "downgradeDetail", "upgradeDetail", "qtyVal", "uitemsHtml"]


def _html():
    with open(TEMPLATE, encoding="utf-8") as fh:
        return fh.read()


def _extract_fn(html, name):
    i = html.find("function " + name + "(")
    if i < 0:
        i = html.find("const " + name + " =")
    if i < 0:
        raise AssertionError("JS helper not found: " + name)
    j, depth, started = i, 0, False
    while j < len(html):
        ch = html[j]
        if ch in "{([":
            depth += 1
            started = True
        elif ch in "})]":
            depth -= 1
        elif ch == ";" and depth <= 0:
            break
        j += 1
        if started and depth == 0 and ch == "}":
            if j + 1 < len(html) and html[j + 1] == ";":
                j += 1
            break
    return html[i:j + 1]


class TestStaticLabels(unittest.TestCase):
    def test_effective_value_labels_and_inventory_mapping(self):
        html = _html()
        self.assertIn("Effective Value", html)
        self.assertIn("RAP-only", html)
        self.assertIn("effective_value:i.effective_value", html)
        self.assertIn("is_rap_only:!!i.is_rap_only", html)

    def test_review_rap_labels_are_sided(self):
        html = _html()
        self.assertIn("Give RAP:", html)
        self.assertIn("Get RAP:", html)

    def test_aim_and_override_provenance_labels(self):
        html = _html()
        self.assertIn("Target aim (target_values.txt)", html)
        self.assertIn("Adjusted aim", html)
        self.assertIn("Aim window", html)
        self.assertIn("Aim deviation", html)
        self.assertIn("Market overpay", html)
        self.assertIn("custom_values.txt", html)

    def test_step2_blank_override_hint_is_truthful(self):
        html = _html()
        self.assertIn("custom_values.txt when present", html)
        self.assertNotIn("blank = real Rolimons value", html)

    def test_users_preview_sums_effective_not_raw(self):
        html = _html()
        self.assertIn("i.effective_value", html)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class TestRenderedHelpers(unittest.TestCase):
    """Run the template's own JS helpers under Node."""

    def test_rendered_detail_and_preview_strings(self):
        html = _html()
        src = "\n".join(_extract_fn(html, n) for n in _JS_FUNCS)
        driver = src + r"""
const assert = require("assert");

const d = downgradeDetail({base_name:"Beta", anchor_value:90,
  anchor_is_rap_only:true, item_names:["Alpha","Gamma"], total_value:350,
  overpay_pct:(350-90)/90, avg_demand:2, give_rap:90, get_rap:150});
assert.match(d, /Give: Beta \(90 RAP-only\)/);
assert.match(d, /Give RAP: 90/);
assert.match(d, /Get RAP: 150/);
const d2 = downgradeDetail({base_name:"A", anchor_value:null,
  anchor_is_rap_only:false, item_names:["B"], total_value:100,
  overpay_pct:null, avg_demand:-1, give_rap:null, get_rap:50});
assert.match(d2, /Give RAP: -/);
assert.match(d2, /Get RAP: 50/);

const ufxt = {give_names:["Alpha","Alpha","Beta"], robux_added:100,
  give_value:30100, get_name:"Zeta", get_value:28400, get_is_rap_only:false,
  give_pricing:[
    {id:1,name:"Alpha",quantity:2,effective_value:11000,source:"ui_override",is_rap_only:false},
    {id:2,name:"Beta",quantity:1,effective_value:8000,source:"custom_values.txt",is_rap_only:false}],
  target_aim:28400, adjusted_target_aim:30104, target_window:[29802.96,30405.04],
  overpay_pct:30100/30104-1, market_overpay_pct:30100/28400-1,
  avg_demand:2, give_rap:26000, get_rap:26000};
assert.strictEqual(
  ufxt.give_pricing.reduce((s,p)=>s+p.effective_value*p.quantity,0) + ufxt.robux_added,
  ufxt.give_value);
const u = upgradeDetail(ufxt);
assert.match(u, /Give: Alpha x 2, Beta, Robux 100 \(30,100\)/);
assert.match(u, /Alpha x2 @11,000 \(UI override\)/);
assert.match(u, /Beta @8,000 \(custom_values\.txt\)/);
assert.match(u, /Get: Zeta \(28,400\)/);
assert.match(u, /Target aim \(target_values\.txt\): 28,400/);
assert.match(u, /Adjusted aim: 30,104/);
assert.match(u, /Aim window: 29,802\.96\S*30,405\.04/);
assert.match(u, /Aim deviation: -0\.01%/);
assert.match(u, /Market overpay: 5\.99%/);
assert.match(u, /Give RAP: 26,000/);
assert.match(u, /Get RAP: 26,000/);

const o = upgradeDetail({give_names:["A"], robux_added:0, give_value:30000,
  get_name:"RapTgt", get_value:25000, get_is_rap_only:true, give_pricing:[],
  target_aim:null, adjusted_target_aim:null, target_window:null,
  overpay_pct:0.2, market_overpay_pct:0.2,
  avg_demand:2, give_rap:10, get_rap:20});
assert.match(o, /Market overpay: 20\.00%/);
assert.match(o, /Get: RapTgt \(25,000 RAP-only\)/);
assert(!/Target aim/.test(o));
assert(!/Aim deviation/.test(o));

assert.strictEqual(qtyVal([{value:-1, effective_value:500, qty:2},
                          {value:100, effective_value:100, qty:1}], 10), 1110);
const ui = uitemsHtml([{id:"60", name:"RapOnly", qty:2, value:-1,
                        effective_value:500, is_rap_only:true, image:""}], 0);
assert.match(ui, /500/);
assert.match(ui, /\(RAP-only\)/);
assert(!/-1/.test(ui));
console.log("node review-label checks OK");
"""
        fd, js_path = tempfile.mkstemp(suffix=".js", prefix="ua_labels_")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(driver)
            r = subprocess.run(["node", js_path], capture_output=True,
                               text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("node review-label checks OK", r.stdout)
        finally:
            os.unlink(js_path)


if __name__ == "__main__":
    unittest.main()
