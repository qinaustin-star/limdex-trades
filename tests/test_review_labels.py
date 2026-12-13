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

_JS_FUNCS = ["esc", "fmt", "fmtNum", "displayValue", "countNames", "pctStr",
             "downgradeDetail", "upgradeDetail", "qtyVal", "itemBadgesFor",
             "reviewBadgeLine", "uitemsHtml"]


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
    def test_inventory_uses_normal_value(self):
        html = _html()
        self.assertIn('id="upgradeValueHeading"', html)
        self.assertNotIn('Effective Value', html)
        self.assertIn('displayValue(i,state.upgradeBasis)', html)
        self.assertIn('${downgradeCardBody(first)}', html)
        self.assertIn('${fmt(displayValue(i))}', html)
        self.assertIn('displayUsd(i)', html)
        self.assertNotIn('effective_value:i.effective_value', html)

    def test_review_rap_labels_are_sided(self):
        html = _html()
        self.assertIn("Give RAP:", html)
        self.assertIn("Get RAP:", html)

    def test_review_omits_pricing_provenance_and_aim_details(self):
        html = _html()
        for text in ("Target aim (target_values.txt)", "Adjusted aim", "Aim window",
                     "Aim deviation", "Market overpay", "custom_values.txt",
                     "RAP-only"):
            self.assertNotIn(text, html)
        self.assertIn("function upgradeDetail", html)
        self.assertIn("Give RAP:", html)
        self.assertIn("Get RAP:", html)

    def test_override_and_combo_fields_have_no_extra_captions(self):
        html = _html()
        self.assertNotIn("(blank = skip)", html)
        self.assertNotIn("Shared override", html)
        self.assertIn('id="overrideHeading"', html)

    def test_users_preview_sums_matching_display_values(self):
        html = _html()
        qty = _extract_fn(html, "qtyVal")
        self.assertIn("displayValue(i)", qty)
        self.assertIn("return null", qty)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class TestRenderedHelpers(unittest.TestCase):
    """Run the template's own JS helpers under Node."""

    def test_rendered_detail_and_preview_strings(self):
        html = _html()
        src = "\n".join(_extract_fn(html, n) for n in _JS_FUNCS)
        badges = os.path.abspath(os.path.join(HERE, "..", "webui", "static", "item-badges.js"))
        market = os.path.abspath(os.path.join(HERE, "..", "webui", "static", "item-market.js"))
        driver = "require(%r);\nconst ItemBadges=require(%r);\n" % (market, badges) + src + r"""
const assert = require("assert");
const state={itemBadgeMap:{"101":["projected"],"303":["hyped"]},inv:[{asset_id:"101",name:"Flagged"}]};
let customCache={"303":{id:"303",name:"Custom flag"}};
function img(x){return x;}

assert.strictEqual(displayValue({value:-1,rap:500}), 500);
assert.strictEqual(displayValue({value:100,rap:500}), 100);
assert.strictEqual(displayValue({value:-1}), null);

const d = downgradeDetail({base_name:"Beta", anchor_value:90,
  anchor_is_rap_only:true, item_names:["Alpha","Gamma"], total_value:350,
  overpay_pct:(350-90)/90, avg_demand:2, give_rap:90, get_rap:150});
assert.match(d, /Give: Beta \(90\)/);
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
assert.match(u, /Get: Zeta \(28,400\)/);
assert.match(u, /Overpay: -0\.01%/);
assert.match(u, /Give RAP: 26,000/);
assert.match(u, /Get RAP: 26,000/);
for (const extra of ["UI override", "custom_values.txt", "Target aim", "Aim window",
                     "Adjusted aim", "Market overpay", "RAP-only", "@11,000"])
  assert(!u.includes(extra), extra);

const o = upgradeDetail({give_names:["A"], robux_added:0, give_value:30000,
  get_name:"RapTgt", get_value:25000, get_is_rap_only:true, give_pricing:[],
  target_aim:null, adjusted_target_aim:null, target_window:null,
  overpay_pct:0.2, market_overpay_pct:0.2,
  avg_demand:2, give_rap:10, get_rap:20});
assert.match(o, /Overpay: 20\.00%/);
assert.match(o, /Get: RapTgt \(25,000\)/);
assert(!/Target aim|Aim deviation|Market overpay|RAP-only/.test(o));

assert.strictEqual(qtyVal([{value:-1, effective_value:500, qty:2},
                          {value:100, effective_value:100, qty:1}], 10), 1110);
assert.strictEqual(qtyVal([{value:null,effective_value:500,qty:2}],10),1010);
const ui = uitemsHtml([{id:"60", name:"Unvalued", qty:2, value:-1,
                        rap:500, effective_value:999, is_rap_only:true, image:""}], 0);
assert.match(ui, /999/);
assert(!ui.includes("-1"));
assert(!ui.includes("500"));
assert(!ui.includes("RAP-only"));
const flagged=reviewBadgeLine({path:"custom",payload:{offer:{101:2,303:1},require:{202:1}}});
assert(flagged.includes("Flagged") && flagged.includes("Custom flag"));
assert(!flagged.includes("ID:202") && (flagged.match(/data-badge=/g)||[]).length===2);
const down=reviewBadgeLine({path:"downgrade",payload:{anchor_asset_id:101,item_ids:[101,303]}});
assert.equal((down.match(/data-badge=/g)||[]).length,2);
const up=reviewBadgeLine({path:"upgrade",payload:{give_ids:[101,101],get_id:303}});
assert.equal((up.match(/data-badge=/g)||[]).length,2);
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
