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
        functions = "\n".join(_fn_async(src, name) for name in dict.fromkeys(["generationRequest", *names]))
        driver = PREAMBLE + "\nconst assert=require('node:assert/strict');\n"
        driver += "const PricingState=require(%s);\n" % json.dumps(str(ROOT / "webui/static/pricing-state.js"))
        driver += "const PRICING_BASES=['rolimons_value','routility_value','routility_usd'];\n"
        driver += "const BASIS_LABELS={rolimons_value:'Rolimons Value',routility_value:'RoUtility Value',routility_usd:'USD'};\n"
        driver += "state.pricing=PricingState.create();state.comboBasis='rolimons_value';state.upgradeBasis='rolimons_value';\n"
        driver += "$('comboBasis').disabled=false;$('upgradeBasis').disabled=false;\n"
        driver += "function restoreTargetFocus(){}\n"
        driver += "function generationComplete(){}\n"
        driver += extra + "\n" + functions + "\n" + checks
        result = subprocess.run([NODE, "-e", driver], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_provider_indicators_follow_valid_input_without_generation(self):
        self.js(["validComboTarget", "comboTargetsFor", "configuredComboBases", "providerIndicatorsHTML",
                 "renderComboIndicators", "stashComboDraft"], r"""
pendingAsset='101';state.comboBasis='rolimons_value';comboDrafts={};
$('t2').value='2000';stashComboDraft();
assert.deepEqual(configuredComboBases('101'),['rolimons_value']);
renderComboIndicators();assert.match($('comboProviderIndicators').innerHTML,/rolimons\.svg/);
assert.equal(fetchCalls.length,0);
state.pricingCatalog={'101':{usd:'27.00',usd_available:true}};
assert.deepEqual(configuredComboBases('101'),['rolimons_value']);
""", "let pendingAsset=null,comboDrafts={};")

    def test_combo_ui_has_accessible_edit_and_keeps_keyboard_context_edit(self):
        template=(ROOT/"webui/templates/index.html").read_text(encoding="utf-8")
        self.assertIn("event.key==='ContextMenu'",template)
        self.assertIn("event.key==='ContextMenu'",template)
        self.assertIn("event.shiftKey&&event.key==='F10'",template)
        self.assertNotIn('id="usdIncludeValued"',template)
        self.assertNotIn('id="usdIncludeUnvalued"',template)
        self.assertIn("pricing.basis_inputs.routility_usd.usd_options",template)
        self.assertIn("routility_usd:\"USD\"",template)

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

    def test_routility_unvalued_display_uses_own_rap_not_rolimons_or_usd(self):
        self.js(["displayValue", "displayUsd", "qtyVal"], r"""
state.displayValueBasis='routility_value';
const item={id:'101',value:999,rap:888,qty:2};
for(const value of [null,0,-1,'0','-1']){
 state.pricingCatalog={'101':{value,rap:'75',usd:null,usd_available:false}};
 assert.equal(Number(displayValue(item)),75);
 assert.equal(qtyVal([item],0),150);
 assert.equal(displayUsd(item),'-');
}
state.pricingCatalog['101'].value='100';
assert.equal(Number(displayValue(item)),100);
state.pricingCatalog={'101':{value:null,rap:null}};
assert.equal(displayValue(item),null);
state.pricingCatalog={};assert.equal(displayValue(item),null);
""")

    def test_usd_fields_have_plain_numbers_and_consistent_missing_value(self):
        self.js(["displayUsd", "fmt"], r"""
state.pricingCatalog={'101':{usd_available:true,usd_eligible:false,usd:'12.50'}};
assert.equal(displayUsd({asset_id:'101'}),'12.50');
assert.equal(displayUsd({id:'101'}),'12.50');
assert.equal(displayUsd({asset_id:'missing'}),fmt(null));
assert.equal(PricingState.formatUsd(null),'-');
""")

    def test_usd_field_uses_quote_availability_not_generation_eligibility(self):
        self.js(["displayUsd", "fmt"], r"""
state.pricingCatalog={'101':{usd_available:true,usd_eligible:false,usd:'27.00',priceBasis:'rap'}};
assert.equal(displayUsd({asset_id:'101'}),'27.00');
""")

    def test_combo_plans_collect_all_configured_sources_and_validate_before_work(self):
        self.js(["validComboTarget", "comboTargetsFor", "collectComboPlans"], r"""
comboDrafts={
  rolimons_value:{targets:{2:'2000',3:'',4:''}},
  routility_value:{targets:{2:'1600',3:'',4:''}},
  routility_usd:{targets:{2:'12.50',3:'',4:''}}
};
state.pricing.inputs.routility_usd.usd_options.include_valued=true;
const plans=collectComboPlans('101');
assert.deepEqual(plans.map(p=>[p.basis,p.anchor,p.targets['2']]),[
  ['rolimons_value','101','2000'],['routility_value','101','1600'],['routility_usd','101','12.50']
]);
assert.equal(plans[2].generationSettings.usd_options.include_valued,true);
assert.notEqual(plans[2].generationSettings,state.pricing.inputs.routility_usd);
comboDrafts={routility_usd:{targets:{2:'12.50',3:'',4:''}}};
assert.deepEqual(collectComboPlans('101').map(p=>p.basis),['routility_usd']);
for(const [basis,value] of [['rolimons_value','0'],['rolimons_value','1.5'],['rolimons_value','9007199254740992'],['routility_usd','1e2'],['routility_usd','0']]){
  comboDrafts={[basis]:{targets:{2:value,3:'',4:''}}};
  assert.throws(()=>collectComboPlans('101'),/invalid/);
}
assert.equal(validComboTarget('routility_usd','12.50'),true);
assert.equal(validComboTarget('rolimons_value','1.5'),false);
assert.equal(validComboTarget('routility_usd','1'.repeat(5000)),false);
""", "let comboDrafts={};")

    def test_one_generate_click_posts_each_configured_provider_once(self):
        self.js(["validComboTarget", "comboTargetsFor", "configuredComboBases", "collectComboPlans", "stashComboDraft",
                 "providerIndicatorsHTML", "renderComboIndicators", "generateComboProvider", "syncComboSelection", "runCombo"], r"""
state.comboBasis='rolimons_value';state.pricing=PricingState.create();
comboDrafts={
  rolimons_value:{targets:{2:'2000',3:'',4:''}},
  routility_value:{targets:{2:'1600',3:'',4:''}},
  routility_usd:{targets:{2:'12.50',3:'',4:''}}
};
state.pricing.inputs.routility_usd.usd_options.include_unvalued=true;
pendingAsset='101';$('t2').value='2000';RESP={results:[],generation:{}};
(async()=>{
  await runCombo();
  assert.deepEqual(fetchCalls.map(([url,body])=>[url,body.basis,body.anchor_asset_id,body.targets['2']]),[
    ['/api/combo/generate','rolimons_value','101','2000'],
    ['/api/combo/generate','routility_value','101','1600'],
    ['/api/combo/generate','routility_usd','101','12.50']
  ]);
  assert.equal(fetchCalls[2][1].generation_settings.usd_options.include_unvalued,true);
  assert.equal(genBusy,false);
})().catch(e=>{console.error(e);process.exitCode=1});
""", "let comboDrafts={},pendingAsset='101',genBusy=false,comboView=false;function setGenBusy(){}function renderCards(){}function renderReview(){}function maybeDropWarn(){}function downgradeDetail(){}function clearTargets(){}")

    def test_upgrade_generate_click_uses_one_provider_and_repeated_clicks_accumulate(self):
        self.js(["runUpgrade"], r"""
state.userId='7';state.inv=[];state.pricing=PricingState.create();state.results=[];
state.upgradeBasis='rolimons_value';
fetch=async(url,opts)=>{fetchCalls.push([url,JSON.parse(opts.body)]);return {ok:true,json:async()=>({results:[{group_name:'G',get_id:101,give_ids:[202],generation:{basis:fetchCalls.at(-1)[1].basis}}],generation:{}})};};
(async()=>{
 await runUpgrade();assert.equal(fetchCalls.length,1);assert.equal(fetchCalls[0][1].basis,'rolimons_value');
 state.upgradeBasis='routility_usd';await runUpgrade();
 assert.equal(fetchCalls.length,2);assert.equal(fetchCalls[1][1].basis,'routility_usd');
 assert.deepEqual(state.pricing.resultContributions.map(x=>x.scope),['upgrade:rolimons_value','upgrade:routility_usd']);
})().catch(e=>{console.error(e);process.exitCode=1});
""", "let genBusy=false,contributionSeq=0;function setGenBusy(){}function pushUpgradeCfg(){}function maybeDropWarn(){}function upgradeDetail(){return 'detail'}function noteUpgrade(){}function generationSummary(){return ''}function renderReview(){}")

    def test_partial_provider_failure_keeps_batch_going_and_releases_busy_guard(self):
        self.js(["validComboTarget", "comboTargetsFor", "configuredComboBases", "collectComboPlans", "stashComboDraft",
                 "providerIndicatorsHTML", "renderComboIndicators", "generateComboProvider", "syncComboSelection", "runCombo"], r"""
state.comboBasis='rolimons_value';state.pricing=PricingState.create();
comboDrafts={rolimons_value:{targets:{2:'2000',3:'',4:''}},routility_value:{targets:{2:'1600',3:'',4:''}},routility_usd:{targets:{2:'12.50',3:'',4:''}}};
pendingAsset='101';$('t2').value='2000';$('targetModal').classList.add('open');let calls=0;
fetch=async(url,options)=>{fetchCalls.push([url,JSON.parse(options.body)]);calls++;return calls===2
  ?{ok:false,json:async()=>({error:'fixture offline'})}
  :{ok:true,json:async()=>({results:[],generation:{}})};};
(async()=>{await runCombo();assert.equal(calls,3);assert.equal(genBusy,false);
assert.match($('comboNote').textContent,/RoUtility Value failed: fixture offline/);
assert.doesNotMatch($('comboNote').textContent,/0 combos/);
assert.equal($('targetModal').classList.contains('open'),true);
})().catch(e=>{console.error(e);process.exitCode=1});
""", "let comboDrafts={},pendingAsset='101',genBusy=false,comboView=false;function setGenBusy(){}function renderCards(){}function renderReview(){}function maybeDropWarn(){}function downgradeDetail(){}function clearTargets(){}")

    def test_uncheck_during_batch_rejects_late_response_and_skips_remaining_sources(self):
        self.js(["validComboTarget", "comboTargetsFor", "configuredComboBases", "collectComboPlans", "stashComboDraft",
                 "providerIndicatorsHTML", "renderComboIndicators", "generateComboProvider", "syncComboSelection",
                 "toggleSel", "runCombo"], r"""
state.comboBasis='rolimons_value';state.pricing=PricingState.create();
comboDrafts={rolimons_value:{targets:{2:'2000',3:'',4:''}},routility_value:{targets:{2:'1600',3:'',4:''}},routility_usd:{targets:{2:'12.50',3:'',4:''}}};
pendingAsset='101';state.inv=[{asset_id:'101',selected:true}];$('t2').value='2000';
for(const basis of PRICING_BASES){const i=PricingState.inputsFor(state.pricing,basis);i.selected=['101'];i.combo_targets_by_item['101']={2:'1'};}
let resolveFirst;fetch=(url,options)=>{fetchCalls.push([url,JSON.parse(options.body)]);return new Promise(resolve=>{resolveFirst=resolve;});};
(async()=>{const batch=runCombo();await Promise.resolve();assert.equal(fetchCalls.length,1);
toggleSel('101',$('card'));
resolveFirst({ok:true,json:async()=>({results:[{base_id:101,item_ids:[202,303],size:2}],generation:{}})});
await batch;assert.equal(fetchCalls.length,1);assert.equal(state.inv[0].selected,false);
for(const basis of PRICING_BASES){const i=PricingState.inputsFor(state.pricing,basis);assert.deepEqual(i.selected,[]);assert.equal(i.combo_targets_by_item['101'],undefined);}
assert.equal(state.pricing.resultContributions.length,0);assert.equal(genBusy,false);
})().catch(e=>{console.error(e);process.exitCode=1});
""", "let comboDrafts={},pendingAsset='101',genBusy=false,comboView=false,comboTargets={},comboTargetsByItem={};function setGenBusy(){}function renderCards(){}function renderReview(){}function maybeDropWarn(){}function downgradeDetail(){}function clearTargets(){}function noteCombo(){}")

    def test_double_click_while_provider_pending_starts_only_one_batch(self):
        self.js(["validComboTarget", "comboTargetsFor", "configuredComboBases", "collectComboPlans", "stashComboDraft",
                 "providerIndicatorsHTML", "renderComboIndicators", "generateComboProvider", "syncComboSelection", "runCombo"], r"""
state.comboBasis='rolimons_value';state.pricing=PricingState.create();
comboDrafts={rolimons_value:{targets:{2:'2000',3:'',4:''}},routility_value:{targets:{2:'1600',3:'',4:''}},routility_usd:{targets:{2:'12.50',3:'',4:''}}};
pendingAsset='101';$('t2').value='2000';let resolveFirst;
fetch=(url,options)=>{fetchCalls.push([url,JSON.parse(options.body)]);if(fetchCalls.length===1)return new Promise(resolve=>resolveFirst=resolve);
  return Promise.resolve({ok:true,json:async()=>({results:[],generation:{}})});};
(async()=>{const batch=runCombo();await Promise.resolve();await runCombo();assert.equal(fetchCalls.length,1);
resolveFirst({ok:true,json:async()=>({results:[],generation:{}})});await batch;
assert.equal(fetchCalls.length,3);assert.equal(genBusy,false);
})().catch(e=>{console.error(e);process.exitCode=1});
""", "let comboDrafts={},pendingAsset='101',genBusy=false,comboView=false;function setGenBusy(){}function renderCards(){}function renderReview(){}function maybeDropWarn(){}function downgradeDetail(){}function clearTargets(){}")

    def test_decimal_typing_is_allowed_only_for_usd(self):
        self.js(["numOnly"], r"""
state.comboBasis='routility_usd';assert.equal(numOnly({key:'.'}),true);
state.comboBasis='routility_value';assert.equal(numOnly({key:'.'}),false);
assert.equal(numOnly({key:'5'}),true);assert.equal(numOnly({key:'x'}),false);
""")

    def test_pending_combo_does_not_lock_providers_or_overwrite_new_drafts(self):
        self.js(["setGenBusy", "rotateGenerationBasis", "setComboBasis", "setUpgradeBasis",
                 "validComboTarget", "comboTargetsFor", "configuredComboBases", "collectComboPlans",
                 "stashComboDraft", "providerIndicatorsHTML", "renderComboIndicators",
                 "generateComboProvider", "syncComboSelection", "runCombo"], r"""
state.comboBasis='routility_usd';pendingAsset='101';$('t2').value='12.50';
comboDrafts={routility_usd:{targets:{2:'12.50',3:'',4:''}}};
let finish;fetch=(url,options)=>{fetchCalls.push([url,JSON.parse(options.body)]);return new Promise(resolve=>finish=resolve);};
(async()=>{
 const running=runCombo();await Promise.resolve();
 assert.equal(genBusy,true);assert.equal($('comboGenBtn').disabled,true);
 assert.equal($('comboBasis').disabled,false);assert.equal($('upgradeBasis').disabled,false);
 rotateGenerationBasis('combo');assert.equal(state.comboBasis,'rolimons_value');
 $('t2').value='2000';stashComboDraft();
 rotateGenerationBasis('combo');rotateGenerationBasis('combo');
 assert.equal($('t2').value,'12.50');$('t2').value='13.25';stashComboDraft();
 finish({ok:true,json:async()=>({results:[],generation:{basis:'routility_usd'}})});await running;
 assert.equal(pendingAsset,'101');assert.equal($('t2').value,'13.25');
 assert.equal(comboDrafts.rolimons_value.targets[2],'2000');
 assert.equal(state.pricing.inputs.routility_usd.combo_targets_by_item['101'][2],'12.50');
 assert.equal(fetchCalls[0][1].basis,'routility_usd');assert.equal(fetchCalls[0][1].targets[2],'12.50');
})().catch(e=>{console.error(e);process.exitCode=1});
""", r"""
let comboDrafts={},pendingAsset=null,genBusy=false,comboView=false,comboTargets={},comboTargetsByItem={};
quickCfg={finders:{upgrade:{robux:0,robux_group_amount:100}}};
const nativeTimer=setTimeout;global.setTimeout=(fn,ms)=>nativeTimer(fn,ms).unref();
function renderCards(){}function renderReview(){}function maybeDropWarn(){}function downgradeDetail(){}
function clearTargets(){}function updateBasisIcons(){}function spinSource(){}
function updateUsdRobuxControl(){}function renderInv(){}
""")

    def test_pending_upgrade_freezes_its_input_bank_without_locking_another_provider(self):
        self.js(["setGenBusy", "setUpgradeBasis", "pushUpgradeCfg", "runUpgrade"], r"""
state.userId='7';state.inv=[{asset_id:'101',name:'Fixture',value_typed:'100'}];
state.upgradeBasis='rolimons_value';$('upRobux').value='10';$('upRobuxGroup').value='100';
let finishConfig,finishGeneration;
fetch=(url,options)=>{fetchCalls.push([url,JSON.parse(options.body)]);return new Promise(resolve=>{
 if(url==='/api/config')finishConfig=resolve;else finishGeneration=resolve;
});};
(async()=>{
 const running=runUpgrade();await Promise.resolve();
 assert.equal($('upgradeBasis').disabled,false);assert.equal($('comboBasis').disabled,false);
 setUpgradeBasis('routility_usd');assert.equal(state.upgradeBasis,'routility_usd');
 PricingState.setOverride(state.pricing,'routility_usd','101','1.25');state.inv[0].value_typed='1.25';
 state.pricing.inputs.rolimons_value.upgrade.robux=20;
 finishConfig({ok:true,json:async()=>({ok:true})});
 for(let i=0;i<10&&!finishGeneration;i++)await Promise.resolve();
 const sent=fetchCalls.find(([url])=>url==='/api/upgrade/generate')[1];
 assert.equal(sent.basis,'rolimons_value');assert.equal(sent.value_overrides['101'],100);
 assert.equal(sent.generation_settings.upgrade.robux,10);
 finishGeneration({ok:true,json:async()=>({results:[],generation:{basis:'rolimons_value'}})});await running;
 assert.equal(state.upgradeBasis,'routility_usd');assert.equal(state.inv[0].value_typed,'1.25');
 assert.equal(state.pricing.inputs.rolimons_value.upgrade.robux,20);
})().catch(e=>{console.error(e);process.exitCode=1});
""", r"""
let genBusy=false,contributionSeq=0;quickCfg={finders:{upgrade:{robux:0,robux_group_amount:100}}};
const nativeTimer=setTimeout;global.setTimeout=(fn,ms)=>nativeTimer(fn,ms).unref();
function updateBasisIcons(){}function updateUsdRobuxControl(){}function renderInv(){}
function renderRobuxHint(){}function renderReview(){}function maybeDropWarn(){}
function noteUpgrade(){}function generationSummary(){return ''}function upgradeDetail(){}
""")

    def test_review_search_finds_item_aliases_by_payload_id_for_each_trade_shape(self):
        self.js(["reviewInventoryIndex", "reviewSearchAliases"], r"""
state.pricingCatalog={'202':{acr:'XYZ'}};
state.results=[
 {path:'downgrade',payload:{anchor_asset_id:101,item_ids:[202,202]}},
 {path:'upgrade',payload:{get_id:202,give_ids:[101]}},
 {path:'custom',payload:{offer:{101:1},require:{202:2}}}
];
$('reviewSearch').value='xyz';
$('reviewNoMatch').remove=()=>{};
const rows=state.results.map(()=>({textContent:'Canonical item names',style:{},
 classList:{contains:c=>c==='trade-row'},querySelector:()=>null}));
const found=state.results.map(trade=>reviewSearchAliases(trade,reviewInventoryIndex()).join(' ').toLowerCase().includes('xyz'));
assert.deepEqual(found,[true,true,true]);
assert.deepEqual(state.results[0].payload.item_ids,[202,202]);
""")

    def test_quick_settings_capture_the_provider_and_values_without_waiting_for_config(self):
        self.js(["pushUpgradeCfg"], r"""
state.upgradeBasis='routility_usd';quickCfg=null;
$('upRobux').value='17';$('upRobuxGroup').value='100';
(async()=>{
 const saving=pushUpgradeCfg();
 assert.equal(state.pricing.inputs.routility_usd.upgrade.robux,17);
 state.upgradeBasis='rolimons_value';$('upRobux').value='99';
 await saving;
 assert.equal(state.pricing.inputs.routility_usd.upgrade.robux,17);
 assert.equal(fetchCalls.length,0);
})().catch(e=>{console.error(e);process.exitCode=1});
""", "function renderRobuxHint(){} async function syncQuickSettings(){return new Promise(()=>{});}")

    def test_large_successful_response_is_not_lost_to_javascript_argument_limits(self):
        self.js(["generateComboProvider"], r"""
const scope='downgrade:101:routility_usd',token=PricingState.beginRun(state.pricing,scope);
const rows=Array.from({length:130000},(_,i)=>({base_id:101,item_ids:[i+202,i+202],size:2,total_value:'0.20',group_name:'G'+i,generation:{basis:'routility_usd'}}));
fetch=async()=>({ok:true,json:async()=>({results:rows,generation:{basis:'routility_usd'}})});
(async()=>{
 const result=await generateComboProvider({anchor:'101',basis:'routility_usd',targets:{2:'0.20'},generationSettings:{}},scope,token);
 assert.equal(result.ok,true,result.error);
 assert.equal(state.pricing.resultContributions.length,130000);
 assert.equal(state.results.length,130000);
})().catch(e=>{console.error(e);process.exitCode=1});
""", "let contributionSeq=0;function renderReview(){}function maybeDropWarn(){}function downgradeDetail(){return ''}")

    def test_explicit_transport_timeout_preserves_drafts_without_locking_providers(self):
        self.js(["validComboTarget", "comboTargetsFor", "configuredComboBases", "collectComboPlans", "stashComboDraft",
                 "providerIndicatorsHTML", "renderComboIndicators", "generateComboProvider", "syncComboSelection",
                 "runCombo", "setGenBusy"], r"""
state.comboBasis='routility_usd';pendingAsset='101';$('t2').value='12.50';
let expire;const timers=new Set();
globalThis.setTimeout=callback=>{expire=callback;timers.add(1);return 1;};
globalThis.clearTimeout=id=>timers.delete(id);
fetch=(url,options)=>new Promise((resolve,reject)=>{
  options.signal?.addEventListener('abort',()=>reject(new DOMException('aborted','AbortError')));
});
const request=generationRequest;generationRequest=(url,body)=>request(url,body,60000);
(async()=>{
 const running=runCombo();
 assert.equal($('comboBasis').disabled,false);
 assert.equal(typeof expire,'function','Generation must have a deadline');
 expire();await running;
 assert.equal(genBusy,false);assert.equal($('comboBasis').disabled,false);
 assert.equal($('upgradeBasis').disabled,false);assert.equal($('comboGenBtn').disabled,false);
 assert.match($('comboNote').textContent,/timed out/i);
 assert.equal($('t2').value,'12.50');assert.equal(pendingAsset,'101');assert.equal(timers.size,0);
 assert.equal(state.pricing.resultContributions.length,0);
})().catch(e=>{console.error(e);process.exitCode=1});
""", "let comboDrafts={},pendingAsset=null,genBusy=false,comboView=false;function renderCards(){}function renderReview(){}function maybeDropWarn(){}function downgradeDetail(){}function clearTargets(){}")

    def test_usd_decimal_comparison_handles_long_pasted_numbers_without_bigint_limits(self):
        self.js(["compareDecimalStrings"], r"""
assert.equal(compareDecimalStrings('9'.repeat(5000),'1'),1);
assert.equal(compareDecimalStrings('1.20','1.2'),0);
assert.equal(compareDecimalStrings('10000000000000000000000000000000000000000','9'),1);
""")

    def test_setup_regeneration_blocks_manual_and_duplicate_generation_until_finished(self):
        self.js(["autoGenerate", "generateComboProvider", "validComboTarget", "runCombo", "runUpgrade", "setGenBusy"], r"""
state.regenerateBases=['routility_usd'];
Object.assign(state.pricing.inputs.routility_usd,{selected:['101'],combo_targets_by_item:{'101':{2:'12.50'}}});
let resolveFirst;
fetch=(url,options)=>{fetchCalls.push([url,JSON.parse(options.body)]);return new Promise(resolve=>resolveFirst=resolve);};
(async()=>{
  const loading=autoGenerate();
  assert.equal(fetchCalls.length,1);
  assert.equal(genBusy,true);
  assert.equal($('comboGenBtn').disabled,true);
  await runCombo();await runUpgrade();await autoGenerate();
  assert.equal(fetchCalls.length,1);
  resolveFirst({ok:true,json:async()=>({results:[],generation:{}})});
  await loading;
  assert.equal(genBusy,false);assert.equal($('comboGenBtn').disabled,false);
})().catch(e=>{console.error(e);process.exitCode=1});
""", r"""
let genBusy=false,pendingAsset='202',comboView=false,comboDrafts={};
function setComboBasis(b){state.comboBasis=b;}function setUpgradeBasis(b){state.upgradeBasis=b;}
function renderReview(){}function show(){}function maybeDropWarn(){}
""")

    def test_loading_setup_while_generation_busy_does_not_replace_inputs(self):
        self.js(["applySave"], r"""
$('saveSel').value='fixture';
fetch=(url)=>{fetchCalls.push([url]);return new Promise(()=>{});};
applySave();assert.equal(fetchCalls.length,0);
""", "let genBusy=true;")

    def test_saved_setup_background_upgrade_does_not_take_over_provider_or_edit_bank(self):
        self.js(["autoGenerate", "runUpgrade", "pushUpgradeCfg", "setGenBusy", "setUpgradeBasis"], r"""
state.userId='7';state.inv=[{asset_id:'101',name:'Fixture',value_typed:'100'}];
state.regenerateBases=['routility_usd'];
Object.assign(state.pricing.inputs.routility_usd,{ran_upgrades:true,overrides:{'101':'1.25'},upgrade:{robux:0,robux_group_amount:100}});
state.pricing.inputs.rolimons_value.overrides={'101':'100'};
state.pricing.inputs.routility_value.overrides={'101':'80'};
let finish;fetch=(url,options)=>{fetchCalls.push([url,JSON.parse(options.body)]);return new Promise(resolve=>finish=resolve);};
(async()=>{
 const loading=autoGenerate();
 assert.equal(state.upgradeBasis,'rolimons_value');
 for(let i=0;i<10&&!finish;i++)await Promise.resolve();
 assert.equal(fetchCalls.length,1);assert.equal(fetchCalls[0][1].basis,'routility_usd');
 assert.equal(fetchCalls[0][1].value_overrides['101'],'1.25');
 setUpgradeBasis('routility_value');assert.equal(state.inv[0].value_typed,'80');
 finish({ok:true,json:async()=>({results:[],generation:{basis:'routility_usd'}})});await loading;
 assert.equal(state.upgradeBasis,'routility_value');assert.equal(state.inv[0].value_typed,'80');
})().catch(e=>{console.error(e);process.exitCode=1});
""", r"""
let genBusy=false,contributionSeq=0;const nativeTimer=setTimeout;global.setTimeout=(fn,ms)=>nativeTimer(fn,ms).unref();
function renderReview(){}function show(){}function renderRobuxHint(){}function maybeDropWarn(){}
function updateBasisIcons(){}function updateUsdRobuxControl(){}function renderInv(){}
function noteUpgrade(){}function generationSummary(){return ''}function upgradeDetail(){}
""")

    def test_failed_setup_rerun_clears_only_its_old_results_and_reports_failure(self):
        self.js(["autoGenerate", "generateComboProvider", "validComboTarget", "setGenBusy"], r"""
state.regenerateBases=['routility_usd'];
Object.assign(state.pricing.inputs.routility_usd,{selected:['101','202'],combo_targets_by_item:{'101':{2:'12.50'},'202':{2:'4.00'}}});
const old={path:'downgrade',scope:'downgrade:101:routility_usd',payload:{anchor_asset_id:101,item_ids:[202,303]},generation:{basis:'routility_usd'}};
const other={contributionId:'other',path:'upgrade',scope:'upgrade:rolimons_value',payload:{get_id:101,give_ids:[404],robux_added:0},generation:{basis:'rolimons_value'}};
state.pricing.resultContributions=[old,other];state.results=PricingState.visible(state.pricing.resultContributions);
state.pricing.queueContributions=[old];
let resolveFirst;const messages=[];toast=message=>messages.push(message);
fetch=(url,options)=>{fetchCalls.push([url,JSON.parse(options.body)]);
  if(fetchCalls.length===1)return new Promise(resolve=>resolveFirst=resolve);
  return Promise.resolve({ok:true,json:async()=>({results:[],generation:{}})});
};
(async()=>{
  const loading=autoGenerate();
  assert.deepEqual(state.pricing.resultContributions,[other]);assert.deepEqual(state.results,[other]);
  resolveFirst({ok:false,json:async()=>({error:'anchor is ineligible'})});
  await loading;
  assert.equal(fetchCalls.length,2);assert.deepEqual(state.results,[other]);
  assert.equal(state.pricing.queueContributions[0],old);
  assert.match($('comboNote').textContent,/USD.*101.*anchor is ineligible/);
  assert.match(messages.join(' '),/USD.*101.*anchor is ineligible/);
  assert.equal(genBusy,false);
})().catch(e=>{console.error(e);process.exitCode=1});
""", r"""
let genBusy=false,pendingAsset=null;
function setComboBasis(b){state.comboBasis=b;}function setUpgradeBasis(b){state.upgradeBasis=b;}
function renderReview(){}function show(){}function maybeDropWarn(){}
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
let comboTargets={},comboTargetsByItem={},pendingAsset=null,genBusy=false;const regenerated=[];
function updateBasisIcons(){} function updateUsdRobuxControl(){} function renderInv(){} function renderCards(){}
function renderReview(){} function show(){} async function runCombo(){throw Error('unexpected combo');}
async function runUpgrade(fromLoad,basis){regenerated.push([basis,state.pricing.inputs[basis].overrides['101']]);}
""")

    def test_clear_source_cancels_inflight_empty_results_and_only_its_selection(self):
        self.js(["clearReviewSource", "syncComboSelection", "renderGenerationInfo", "generationSummary", "esc"], r"""
state.inv=[{asset_id:'101',selected:true}];state.pricing.inputs.rolimons_value.selected=['101'];
state.pricing.inputs.routility_value.selected=['101'];
const token=PricingState.beginRun(state.pricing,'downgrade:101:rolimons_value');
(async()=>{await clearReviewSource('rolimons_value');
assert.deepEqual(state.pricing.inputs.rolimons_value.selected,[]);assert.equal(state.inv[0].selected,true);
assert.deepEqual(state.pricing.inputs.routility_value.selected,['101']);
assert.equal(PricingState.acceptsRun(state.pricing,'downgrade:101:rolimons_value',token),false);
})().catch(e=>{console.error(e);process.exitCode=1});
""", "function renderCards(){} function renderReview(){} async function askOk(){return true;}")
