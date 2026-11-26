const assert = require('node:assert/strict');
const P = require('../webui/static/pricing-state.js');

const s = P.create();
P.setOverride(s, 'rolimons_value', '101', '50000');
P.setOverride(s, 'routility_usd', '101', '175.50');
assert.equal(P.inputsFor(s, 'rolimons_value').overrides['101'], '50000');
assert.equal(P.inputsFor(s, 'routility_usd').overrides['101'], '175.50');
assert.equal(P.inputsFor(s, 'routility_value').overrides['101'], undefined);
P.inputsFor(s,'routility_usd').usd_options={include_valued:true};
assert.deepEqual(P.inputsFor(s,'routility_usd').usd_options,
  {include_valued:true,include_unvalued:false});

const usd = {path:'upgrade', group_name:'UpA1', payload:{give_ids:[1,1],get_id:2,robux_added:5}, generation:{basis:'routility_usd'}};
const roli = {...usd, generation:{basis:'rolimons_value'}};
assert.equal(P.visible([usd, roli])[0].group_name, roli.group_name);
assert.equal(P.visible([roli, usd])[0].group_name, roli.group_name);
assert.equal(P.visible(P.clearType([usd, roli], 'rolimons_value'))[0].group_name, usd.group_name);
const old = P.replaceRun(s, 'downgrade:101:routility_usd', [usd]);
assert.equal(old.length, 1);
P.replaceRun(s, 'downgrade:101:routility_usd', []);
assert.equal(s.resultContributions.length, 0);
assert.equal(P.formatUsd('7.8'), '$7.80');
assert.equal(P.formatUsd('0.003'), '$0.003');
assert.equal(P.formatUsd(null), '-');
assert.equal(P.formatUsd('1234.50'), '$1,234.50');
const token1=P.beginRun(s,'upgrade:routility_usd');
const token2=P.beginRun(s,'upgrade:routility_usd');
assert.equal(P.acceptsRun(s,'upgrade:routility_usd',token1),false);
assert.equal(P.acceptsRun(s,'upgrade:routility_usd',token2),true);
P.clearAll(s);
assert.equal(P.acceptsRun(s,'upgrade:routility_usd',token2),false);
const live=P.beginRun(s,'upgrade:rolimons_value');
P.invalidateSource(s,'rolimons_value');
assert.equal(P.acceptsRun(s,'upgrade:rolimons_value',live),false);
const v1={version:1,assets:{'101':50000}};
const migrated=P.migrateSetup(v1);
assert.equal(migrated.version,6);
assert.equal(migrated.pricing_inputs.rolimons_value.overrides['101'],'50000');
assert.equal(Object.hasOwn(migrated.pricing_inputs.rolimons_value,'selected'),false);
assert.equal(Object.hasOwn(migrated.pricing_inputs,'routility_usd'),false);
assert.equal(migrated.pricing_inputs.rolimons_value.ran_upgrades,false);
assert.deepEqual(P.migrateSetup(migrated),migrated);
assert.deepEqual(v1,{version:1,assets:{'101':50000}});
for(let version=1;version<=5;version++){
  const old={version,assets:{'101':'50000'},combo_targets:{2:'120',3:'',4:''},
    combo_targets_by_item:{'101':{2:'110'}},selected:['101'],ran_upgrades:true};
  const converted=P.migrateSetup(old).pricing_inputs.rolimons_value;
  assert.equal(converted.overrides['101'],'50000');
  assert.deepEqual(converted.combo_targets,{2:'120',3:'',4:''});
  assert.deepEqual(converted.combo_targets_by_item,{'101':{2:'110'}});
  assert.equal(Object.hasOwn(P.migrateSetup(old).pricing_inputs,'routility_value'),false);
}
const explicitEmpty={version:6,pricing_inputs:{routility_usd:{selected:[],combo_targets:{},overrides:{}}}};
assert.deepEqual(P.migrateSetup(explicitEmpty),explicitEmpty);
assert.throws(()=>P.migrateSetup({version:7,assets:{}}),/unsupported/);
const clearState=P.create();
const clearTokens={};
for(const basis of ['rolimons_value','routility_value','routility_usd']){
  Object.assign(P.inputsFor(clearState,basis),{selected:['101','202'],
    combo_targets_by_item:{'101':{'2':'100'},'202':{'2':'200'}}});
  clearTokens[basis]=P.beginRun(clearState,`downgrade:101:${basis}`);
}
const upgrade={path:'upgrade',payload:{give_ids:[202],get_id:101,robux_added:0},generation:{basis:'rolimons_value'}};
const down={path:'downgrade',payload:{anchor_asset_id:'101',item_ids:[202]},generation:{basis:'routility_usd'}};
clearState.resultContributions=[down,upgrade];clearState.queueContributions=[{path:'downgrade',payload:{anchor_asset_id:'101',item_ids:[202]}}];
P.setOverride(clearState,'routility_usd','101','1.25');
P.clearComboItem(clearState,'101');
for(const basis of ['rolimons_value','routility_value','routility_usd']){
  assert.deepEqual(P.inputsFor(clearState,basis).selected,['202']);
  assert.equal(P.inputsFor(clearState,basis).combo_targets_by_item['101'],undefined);
  assert.deepEqual(P.inputsFor(clearState,basis).combo_targets_by_item['202'],{'2':'200'});
  assert.equal(P.acceptsRun(clearState,`downgrade:101:${basis}`,clearTokens[basis]),false);
}
assert.deepEqual(clearState.resultContributions,[upgrade]);
assert.equal(P.inputsFor(clearState,'routility_usd').overrides['101'],'1.25');
assert.equal(clearState.queueContributions.length,1);
const usdEntry={path:'upgrade',payload:{give_ids:[101,101],get_id:202,robux_added:100},
  generation:{basis:'routility_usd',unit:'usd',pricing:{effective_prices:{'101':'1.25','202':'3.00'},
    conversion:{enabled:true,usd_per_1000:'1.00'}}}};
assert.equal(P.usdQueueTotal([usdEntry]),'2.60');
assert.equal(P.usdQueueTotal([{...usdEntry,generation:{...usdEntry.generation,
  pricing:{...usdEntry.generation.pricing,effective_prices:{'202':'3.00'}}}}]),null);
assert.equal(P.usdQueueTotal([{...usdEntry,generation:{...usdEntry.generation,
  pricing:{...usdEntry.generation.pricing,conversion:{enabled:false,usd_per_1000:'1.00'}}}}]),null);
console.log('pricing state checks OK');
