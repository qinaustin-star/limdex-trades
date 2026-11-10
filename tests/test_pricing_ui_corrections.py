"""Offline behavior checks for provider controls and pricing-state corrections."""
import json
from pathlib import Path
import subprocess
import unittest

from tests.test_send_ux import NODE, PREAMBLE, _fn_async, _script

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(NODE, "Node required")
class PricingUiCorrections(unittest.TestCase):
    def js(self, names, checks, extra=""):
        src = _script()
        functions = "\n".join(_fn_async(src, name) for name in names)
        driver = PREAMBLE + "\nconst assert=require('node:assert/strict');\n"
        driver += "const PricingState=require(%s);\n" % json.dumps(str(ROOT / "webui/static/pricing-state.js"))
        driver += "const PRICING_BASES=['rolimons_value','routility_value','routility_usd'];\n"
        driver += "const BASIS_LABELS={rolimons_value:'Rolimons Value',routility_value:'Routility Value',routility_usd:'Routility USD'};\n"
        driver += "state.pricing=PricingState.create();state.comboBasis='rolimons_value';state.upgradeBasis='rolimons_value';\n"
        driver += extra + "\n" + functions + "\n" + checks
        result = subprocess.run([NODE, "-e", driver], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_preview_values_use_ids_effective_values_and_provider(self):
        self.js(["displayValue", "qtyVal"], r"""
state.displayValueBasis='rolimons_value';
assert.equal(displayValue({id:'101',value:-1,rap:200,effective_value:250}),250);
assert.equal(qtyVal([{id:'101',value:-1,rap:200,qty:2}],0),400);
state.displayValueBasis='routility_value';state.pricingCatalog={'101':{value:'80'}};
assert.equal(Number(displayValue({id:'101',value:100})),80);
assert.equal(qtyVal([{id:'101',value:100,qty:2}],0),160);
assert.equal(qtyVal([{id:'missing',value:100}],0),null);
""")

    def test_custom_search_items_are_keyboard_operable(self):
        self.js(["searchCard", "esc", "itemBadgesFor"], r"""
const html=searchCard({id:'101',name:'Fixture'},'customAdd(101)',false,1);
assert.match(html,/role="button"/);assert.match(html,/tabindex="0"/);assert.match(html,/onkeydown=/);
""", "const ItemBadges=require('./webui/static/item-badges.js');function valRap(){return '';}")

    def test_usd_fields_have_plain_numbers_and_consistent_missing_value(self):
        self.js(["displayUsd", "fmt"], r"""
state.pricingCatalog={'101':{usd_eligible:true,usd:'12.50'}};
assert.equal(displayUsd({asset_id:'101'}),'12.50');
assert.equal(displayUsd({id:'101'}),'12.50');
assert.equal(displayUsd({asset_id:'missing'}),fmt(null));
assert.equal(PricingState.formatUsd(null),'-');
""")

    def test_decimal_typing_is_allowed_only_for_usd(self):
        self.js(["numOnly"], r"""
state.comboBasis='routility_usd';assert.equal(numOnly({key:'.'}),true);
state.comboBasis='routility_value';assert.equal(numOnly({key:'.'}),false);
assert.equal(numOnly({key:'5'}),true);assert.equal(numOnly({key:'x'}),false);
""")

    def test_remove_visible_recipe_removes_hidden_duplicates(self):
        self.js(["removeResult"], r"""
const a={path:'downgrade',payload:{anchor_asset_id:'101',item_ids:[202,202]},generation:{basis:'rolimons_value'},contributionId:'a'};
const b={...a,generation:{basis:'routility_value'},contributionId:'b'};
state.pricing.resultContributions=[a,b];state.results=PricingState.visible([a,b]);
removeResult('a');assert.equal(state.results.length,0);assert.equal(state.pricing.resultContributions.length,0);
""")

    def test_settings_diff_never_resends_untouched_secrets(self):
        self.js(["settingsChanges"], r"""
const before={credentials:{roblox_cookie:'old-fixture'},app:{user_id:1000},pricing:{robux_conversion:{enabled:true,usd_per_1000:'3'}},routility_drop_detection:{enabled:false}};
const after=JSON.parse(JSON.stringify(before));after.routility_drop_detection.enabled=true;
assert.deepEqual(settingsChanges(before,after),{routility_drop_detection:{enabled:true}});
assert.deepEqual(settingsChanges(before,before),{});
after.pricing.robux_conversion.usd_per_1000='4';
assert.deepEqual(settingsChanges(before,after),{pricing:{robux_conversion:{usd_per_1000:'4'}},routility_drop_detection:{enabled:true}});
assert.deepEqual(settingsChanges({price_ranges:{'0-100':10,'101-200':20}},{price_ranges:{'101-200':20}}),{price_ranges:{'0-100':null}});
""")

    def test_queue_estimates_understand_generated_recipe_shapes(self):
        self.js(["queueOfferSummary"], r"""
state.inv=[{asset_id:'101',value:100,rap:90},{asset_id:'202',value:-1,rap:20}];
const rows=[{path:'downgrade',payload:{anchor_asset_id:'101',item_ids:[202,202]},generation:{basis:'rolimons_value'}},
{path:'upgrade',payload:{give_ids:[202,202],get_id:101,robux_added:10},generation:{basis:'rolimons_value'}}];
assert.match(queueOfferSummary(rows),/150/);
assert.match(queueOfferSummary([{path:'custom',payload:{offer:{'missing':1},require:{'101':1}}}]),/unavailable/i);
""")

    def test_source_switch_restores_only_its_own_overrides(self):
        self.js(["setUpgradeBasis"], r"""
state.inv=[{asset_id:'101',value_typed:'100'}];
state.pricing.inputs.rolimons_value.overrides={'101':'100'};
state.pricing.inputs.routility_value.overrides={'101':'80'};
state.pricing.inputs.routility_usd.overrides={'101':'1.25'};
for(const [basis,want] of [['routility_value','80'],['routility_usd','1.25'],['rolimons_value','100']]){
  setUpgradeBasis(basis);assert.equal(state.inv[0].value_typed,want);
}
""", "function updateBasisIcons(){} function updateUsdRobuxControl(){} function renderInv(){}")

    def test_save_regeneration_uses_each_provider_bank_and_restores_active_source(self):
        self.js(["autoGenerate", "setComboBasis", "syncComboSelection", "setUpgradeBasis"], r"""
state.inv=[{asset_id:'101',value_typed:'100'}];state.comboBasis='routility_value';state.upgradeBasis='rolimons_value';
for(const [b,v] of [['rolimons_value','100'],['routility_value','80'],['routility_usd','1.25']]){
  Object.assign(state.pricing.inputs[b],{overrides:{'101':v},ran_upgrades:true});
}
(async()=>{await autoGenerate();assert.deepEqual(regenerated,[['rolimons_value','100'],['routility_value','80'],['routility_usd','1.25']]);
assert.equal(state.comboBasis,'routility_value');assert.equal(state.upgradeBasis,'rolimons_value');})().catch(e=>{console.error(e);process.exitCode=1});
""", r"""
let comboTargets={},comboTargetsByItem={},pendingAsset=null;const regenerated=[];
function updateBasisIcons(){} function updateUsdRobuxControl(){} function renderInv(){} function renderCards(){}
function renderReview(){} function show(){} async function runCombo(){throw Error('unexpected combo');}
async function runUpgrade(){regenerated.push([state.upgradeBasis,state.inv[0].value_typed]);}
""")

    def test_clear_source_cancels_inflight_empty_results_and_only_its_selection(self):
        self.js(["clearReviewSource", "syncComboSelection"], r"""
state.inv=[{asset_id:'101',selected:true}];state.pricing.inputs.rolimons_value.selected=['101'];
state.pricing.inputs.routility_value.selected=['101'];
const token=PricingState.beginRun(state.pricing,'downgrade:101:rolimons_value');
(async()=>{await clearReviewSource('rolimons_value');
assert.deepEqual(state.pricing.inputs.rolimons_value.selected,[]);assert.equal(state.inv[0].selected,false);
assert.deepEqual(state.pricing.inputs.routility_value.selected,['101']);
assert.equal(PricingState.acceptsRun(state.pricing,'downgrade:101:rolimons_value',token),false);
})().catch(e=>{console.error(e);process.exitCode=1});
""", "function renderCards(){} function renderReview(){} async function askOk(){return true;}")
