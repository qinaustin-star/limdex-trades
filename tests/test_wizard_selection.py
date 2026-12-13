"""Behavioral checks for the downgrade target popup's commit boundary."""
import subprocess
import unittest

from tests.test_wizard_ux import NODE, PREAMBLE, _fn, _script

FUNCTIONS = (
    "esc", "fmt", "displayValue", "displayUsd", "displayValueRow",
    "itemBadgesFor", "toggleSel", "itemGroups",
    "inventoryCardBody", "downgradeCardBody", "cardHTML", "renderCards", "renderInv",
    "validComboTarget", "comboTargetsFor", "configuredComboBases", "collectComboPlans", "stashComboDraft",
    "providerIndicatorsHTML", "renderComboIndicators", "generationRequest", "generateComboProvider",
    "clearTargets", "closeTargets", "showTargets", "restoreTargetFocus", "comboFor", "runCombo",
    "noteCombo", "countNames", "pctStr", "downgradeDetail", "autoGenerate", "setComboBasis", "syncComboSelection", "setUpgradeBasis",
)
SUPPORT = r'''
const PricingState=require('./webui/static/pricing-state.js');
const ItemBadges=require('./webui/static/item-badges.js');
require('./webui/static/item-market.js');
const PRICING_BASES=['rolimons_value','routility_value','routility_usd'];
let contributionSeq=0;
const assert=require('node:assert/strict');
const img=x=>x;
let invError=false, genBusy=false, acceptOdd=true, responseResults=[];
const requests=[], toastMessages=[];
function toast(msg){toastMessages.push(msg);}
function setGenBusy(b){ $('comboGenBtn').disabled=b; }
function generationComplete(){}
async function askOk(){ return acceptOdd; }
async function fetch(url,options){
  requests.push({url,body:JSON.parse(options.body)});
  return {ok:true,json:async()=>({results:responseResults})};
}
function maybeDropWarn(){}
function generationSummary(){ return ''; }
function renderReview(){}
function updateBasisIcons(){}
function updateUsdRobuxControl(){}
function show(){}
async function runUpgrade(){ throw Error('Unexpected upgrade generation'); }
function setup(selected=false){
  state.pricing=PricingState.create(); state.comboBasis='rolimons_value'; state.upgradeBasis='rolimons_value';
  state.inv=[{idx:0,asset_id:'50',name:'A',acronym:'',selected,value:100,rap:90,
    ccid:'a',serial_number:1,value_typed:'',image_url:'',is_on_hold:false,
    upgrade_excluded:false,hard_excluded:false}];
  state.pricing.inputs.rolimons_value.selected=selected?['50']:[];
  state.results=[];
  state.wantUpgrades=false;
  comboTargets={2:'',3:'',4:''};
  comboTargetsByItem=state.pricing.inputs.rolimons_value.combo_targets_by_item;
  requests.length=0; toastMessages.length=0; responseResults=[];
  $('comboNote').textContent='';
  return new El('card');
}
'''


@unittest.skipUnless(NODE, "Node required")
class WizardSelectionTest(unittest.TestCase):
    def assert_js(self, scenario):
        source = _script()
        helpers = "\n".join(_fn(source, name) for name in FUNCTIONS)
        driver = (PREAMBLE + helpers + SUPPORT
                  + "\n(async()=>{" + scenario
                  + "\n})().catch(e=>{console.error(e);process.exitCode=1;});")
        out = subprocess.run([NODE, "-e", driver], capture_output=True,
                             text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_inventory_cards_and_table_use_current_badge_snapshot(self):
        self.assert_js(r'''
const card=setup();
state.inv[0].badges=['rare'];
state.itemBadgeMap={'50':['projected','hyped','hoarded','ultra-rare']};
assert.equal((cardHTML(state.inv[0],'noop()').match(/data-badge=/g)||[]).length,4);
state.itemBadgeMap={'50':[]};
assert.equal((cardHTML(state.inv[0],'noop()').match(/data-badge=/g)||[]).length,0);
state.itemBadgeMap={};
renderInv();
assert($('invBody').innerHTML.includes('data-badge="rare"'));
''')

    def test_open_and_cancel_do_not_commit_selection(self):
        self.assert_js(r'''
const card=setup();
toggleSel('50',card);
assert.equal(pendingAsset,'50');
assert.equal($('targetModal').classList.contains('open'),true);
assert.equal(state.inv[0].selected,false);
assert.equal(card.classList.contains('selected'),false);
closeTargets();
assert.equal(state.inv[0].selected,false);
assert.equal($('comboNote').textContent,'');
''')

    def test_all_whitespace_targets_do_nothing(self):
        self.assert_js(r'''
const card=setup();
toggleSel('50',card);
$('t2').value=' '; $('t3').value='\t'; $('t4').value='\n';
const before=JSON.stringify({results:state.results,targets:comboTargetsByItem,
  global:comboTargets,note:$('comboNote').textContent});
await runCombo();
assert.equal(requests.length,0);
assert.equal(state.inv[0].selected,false);
assert.equal(JSON.stringify({results:state.results,targets:comboTargetsByItem,
  global:comboTargets,note:$('comboNote').textContent}),before);
assert.equal($('targetModal').classList.contains('open'),true);
''')

    def test_clearing_saved_combo_totals_and_generating_clears_combo_state(self):
        self.assert_js(r'''
const card=setup(true);
const old={path:'downgrade',base_id:50,group_name:'DownA1',detail:'old',payload:{}};
state.results=[old];
comboTargetsByItem['50']={2:'100',3:'',4:''};
comboTargets={2:'100',3:'',4:''};
$('comboNote').textContent='Existing generated trades';
comboFor('50');
clearTargets();
await runCombo();
assert.equal(requests.length,0);
assert.equal(state.inv[0].selected,false);
assert.deepEqual(state.results,[]);
assert.equal(comboTargetsByItem['50'],undefined);
assert.deepEqual(comboTargets,{2:'',3:'',4:''});
assert.equal($('targetModal').classList.contains('open'),false);
''')

    def test_invalid_or_declined_targets_do_not_commit(self):
        self.assert_js(r'''
const card=setup();
toggleSel('50',card);
$('t2').value='abc';
await runCombo();
assert.equal(requests.length,0);
assert.equal(state.inv[0].selected,false);
assert.deepEqual(comboTargetsByItem,{});
$('t2').value='200'; $('t3').value='100'; acceptOdd=false;
await runCombo();
assert.equal(requests.length,0);
assert.equal(state.inv[0].selected,false);
assert.deepEqual(comboTargetsByItem,{});
assert.equal($('targetModal').classList.contains('open'),true);
''')

    def test_valid_generation_commits_selection_and_targets(self):
        self.assert_js(r'''
const card=setup();
responseResults=[{base_id:50,base_name:'A',group_name:'DownA1',item_ids:[60,61],
  item_names:['B','C'],size:2,total_value:100,anchor_value:100,overpay_pct:0,
  avg_demand:2,give_rap:90,get_rap:80}];
toggleSel('50',card);
$('t2').value='100'; $('t3').value=''; $('t4').value='';
await runCombo();
assert.equal(requests.length,1);
assert.equal(requests[0].url,'/api/combo/generate');
assert.deepEqual(requests[0].body.anchor_asset_id,'50');
assert.deepEqual(requests[0].body.targets,{2:'100',3:'',4:''});
assert.equal(requests[0].body.basis,'rolimons_value');
assert.deepEqual(requests[0].body.generation_settings.overrides,{});
assert.equal(state.inv[0].selected,true);
assert.deepEqual(comboTargetsByItem['50'],{2:'100',3:'',4:''});
assert.equal($('targetModal').classList.contains('open'),false);
assert.equal(state.results.length,1);
''')

    def test_successful_empty_result_does_not_leave_a_count_summary(self):
        self.assert_js(r'''
const card=setup();
responseResults=[];
toggleSel('50',card);
$('t2').value='100';
await runCombo();
assert.equal(requests.length,1);
assert.equal($('comboNote').textContent,'');
''')

    def test_deselect_removes_results_without_false_empty_message(self):
        self.assert_js(r'''
const card=setup(true);
card.classList.add('selected');
state.results=[{path:'downgrade',base_id:50}];
toggleSel('50',card);
assert.equal(state.inv[0].selected,false);
assert.equal(card.classList.contains('selected'),false);
assert.equal(state.results.length,0);
assert.equal($('comboNote').textContent,'');
''')

    def test_unchecking_clears_all_provider_combo_banks_and_cancels_tokens(self):
        self.assert_js(r'''
const card=setup(true);
const tokens={};
for(const basis of PRICING_BASES){
  const inputs=PricingState.inputsFor(state.pricing,basis);
  inputs.selected=['50'];inputs.combo_targets_by_item['50']={2:'100'};
  tokens[basis]=PricingState.beginRun(state.pricing,`downgrade:50:${basis}`);
  state.pricing.resultContributions.push({path:'downgrade',payload:{anchor_asset_id:'50',item_ids:[60]},generation:{basis},scope:`downgrade:50:${basis}`});
}
const upgrade={path:'upgrade',payload:{give_ids:[60],get_id:50,robux_added:0},generation:{basis:'rolimons_value'}};
state.pricing.resultContributions.push(upgrade);
state.pricing.queueContributions=[{path:'downgrade',payload:{anchor_asset_id:'50',item_ids:[60]}}];
toggleSel('50',card);
assert.equal(state.inv[0].selected,false);
for(const basis of PRICING_BASES){
  const inputs=PricingState.inputsFor(state.pricing,basis);
  assert.deepEqual(inputs.selected,[]);assert.equal(inputs.combo_targets_by_item['50'],undefined);
  assert.equal(PricingState.acceptsRun(state.pricing,`downgrade:50:${basis}`,tokens[basis]),false);
}
assert.deepEqual(state.pricing.resultContributions,[upgrade]);
assert.equal(state.pricing.queueContributions.length,1);
''')

    def test_save_regeneration_skips_blank_targets_without_mutating_results(self):
        self.assert_js(r'''
setup(true);
const old={path:'downgrade',base_id:50,detail:'saved result'};
state.results=[old];
comboTargetsByItem['50']={2:' ',3:'',4:''};
state.pricing.inputs.rolimons_value.combo_targets_by_item=comboTargetsByItem;
await autoGenerate();
assert.equal(requests.length,0);
assert.equal(state.inv[0].selected,true);
assert.deepEqual(state.results,[old]);
assert.equal($('comboNote').textContent,'');
''')

    def test_finishing_combo_batch_preserves_new_or_reopened_editor_drafts(self):
        for scenario in ("edit", "reopen", "reopen-unchanged", "other"):
            with self.subTest(scenario=scenario):
                self.assert_js("const scenario=" + repr(scenario) + ";" + r'''
const card=setup();toggleSel('50',card);$('t2').value='100';
let resolveFirst;
fetch=()=>new Promise(resolve=>resolveFirst=resolve);
const batch=runCombo();
if(scenario!=='edit'){
  closeTargets();
  if(scenario.startsWith('reopen'))comboFor('50');
  else{
    state.inv.push({asset_id:'60',name:'B',selected:false,value:200,rap:180});
    toggleSel('60',new El('other-card'));
  }
}
const expected=scenario==='reopen-unchanged'?'100':'400';
$('t2').value=expected;stashComboDraft();
resolveFirst({ok:true,json:async()=>({results:[]})});await batch;
assert.equal($('targetModal').classList.contains('open'),true);
assert.equal(pendingAsset,scenario==='other'?'60':'50');
assert.equal($('t2').value,expected);assert.equal(comboDrafts.rolimons_value.targets[2],expected);
assert.equal(state.pricing.inputs.rolimons_value.combo_targets_by_item['50'][2],'100');
assert.equal(genBusy,false);
''')

    def test_finishing_setup_regeneration_does_not_close_a_new_editor(self):
        self.assert_js(r'''
setup(true);state.regenerateBases=['rolimons_value'];
state.pricing.inputs.rolimons_value.combo_targets_by_item['50']={2:'100'};
let resolveFirst;fetch=()=>new Promise(resolve=>resolveFirst=resolve);
const loading=autoGenerate();
state.inv.push({asset_id:'60',name:'B',selected:false,value:200,rap:180});
toggleSel('60',new El('other-card'));$('t2').value='400';stashComboDraft();
resolveFirst({ok:true,json:async()=>({results:[]})});await loading;
assert.equal($('targetModal').classList.contains('open'),true);
assert.equal(pendingAsset,'60');assert.equal($('t2').value,'400');
assert.equal(comboDrafts.rolimons_value.targets[2],'400');
''')

    def test_setup_regeneration_keeps_new_editor_on_its_original_provider(self):
        self.assert_js(r'''
setup(true);setComboBasis('routility_usd');state.regenerateBases=['rolimons_value'];
state.pricing.inputs.rolimons_value.combo_targets_by_item['50']={2:'100'};
let resolveFirst;fetch=()=>new Promise(resolve=>resolveFirst=resolve);
const loading=autoGenerate();
assert.equal(state.comboBasis,'routility_usd');
state.inv.push({asset_id:'60',name:'B',selected:false,value:200,rap:180});
toggleSel('60',new El('other-card'));$('t2').value='4.00';stashComboDraft();
resolveFirst({ok:true,json:async()=>({results:[]})});await loading;
assert.equal(state.comboBasis,'routility_usd');assert.equal(pendingAsset,'60');
assert.equal($('t2').value,'4.00');assert.equal(comboDrafts.routility_usd.targets[2],'4.00');
assert.deepEqual(collectComboPlans('60').map(plan=>[plan.basis,plan.targets[2]]),[['routility_usd','4.00']]);
''')


if __name__ == "__main__":
    unittest.main()
