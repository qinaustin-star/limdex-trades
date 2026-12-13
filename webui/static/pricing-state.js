(function (root) {
  'use strict';
  const BASES = ['rolimons_value', 'routility_value', 'routility_usd'];
  const PRIORITY = {rolimons_value: 0, routility_value: 1, routility_usd: 2, custom: 3};
  let nextId = 1;

  function recipeKey(entry) {
    if (!entry || typeof entry !== 'object') throw new TypeError('invalid trade entry');
    const p = entry.payload || entry;
    let offer, require, offerRobux = 0, requireRobux = 0;
    if (entry.path === 'downgrade') { offer = {[p.anchor_asset_id]: 1}; require = p.item_ids; }
    else if (entry.path === 'upgrade') {
      offer = p.give_ids; require = {[p.get_id]: 1}; offerRobux = p.robux_added || 0;
    } else if (entry.path === 'custom') {
      offer = p.offer; require = p.require; offerRobux = p.offer_robux || 0; requireRobux = p.require_robux || 0;
    } else { offer = p.offer; require = p.require; offerRobux = p.offer_robux || 0; requireRobux = p.require_robux || 0; }
    const side = value => {
      const counts = new Map();
      if (Array.isArray(value)) for (const id of value) counts.set(String(id), (counts.get(String(id)) || 0) + 1);
      else if (value && typeof value === 'object') for (const [id, qty] of Object.entries(value)) counts.set(String(id), qty);
      else throw new TypeError('invalid recipe side');
      return [...counts].sort((a,b)=>BigInt(a[0])<BigInt(b[0])?-1:BigInt(a[0])>BigInt(b[0])?1:0);
    };
    if (!Number.isSafeInteger(offerRobux) || offerRobux < 0 || !Number.isSafeInteger(requireRobux) || requireRobux < 0)
      throw new TypeError('invalid Robux');
    return JSON.stringify([side(offer), offerRobux, side(require), requireRobux]);
  }
  function source(entry) {
    const basis = entry && entry.generation && entry.generation.basis;
    return Object.hasOwn(PRIORITY, basis) ? basis : entry && entry.path === 'custom' ? 'custom' : 'rolimons_value';
  }
  function withIds(entries) {
    return entries.map(entry => entry.contributionId ? entry : {...entry, contributionId: `c${nextId++}`});
  }
  function visible(entries) {
    const winners = new Map(), order = [];
    for (const entry of withIds(entries)) {
      const key = recipeKey(entry);
      if (!winners.has(key)) { winners.set(key, entry); order.push(key); }
      else if (PRIORITY[source(entry)] < PRIORITY[source(winners.get(key))]) winners.set(key, entry);
    }
    return order.map(key => winners.get(key));
  }
  function defaults(basis) { return {overrides:{}, combo_targets:{}, combo_targets_by_item:{}, selected:[], upgrade:{}, ran_upgrades:false, ...(basis==='routility_usd'?{usd_options:{include_valued:false,include_unvalued:false}}:{})}; }
  function create() { return {inputs: Object.fromEntries(BASES.map(b => [b, defaults(b)])), resultContributions:[], queueContributions:[], runTokens:{}, clearEpoch:0}; }
  function inputsFor(state, basis) {
    if (!BASES.includes(basis)) throw new TypeError('invalid pricing basis');
    state.inputs[basis] ||= defaults(basis);
    if(basis==='routility_usd') state.inputs[basis].usd_options={include_valued:false,include_unvalued:false,...(state.inputs[basis].usd_options||{})};
    return state.inputs[basis];
  }
  function setOverride(state, basis, id, raw) {
    const inputs = inputsFor(state, basis), key = String(id);
    if (raw === '' || raw == null) delete inputs.overrides[key]; else inputs.overrides[key] = String(raw);
  }
  function replaceRun(state, scope, contributions) {
    const field = scope === 'queue' ? 'queueContributions' : 'resultContributions';
    const prior = state[field] || [];
    state[field] = withIds(prior.filter(x => x.scope !== scope).concat(contributions.map(x => ({...x, scope, contributionId:`c${nextId++}`}))));
    return state[field];
  }
  function clearType(contributions, wanted) { return contributions.filter(x => source(x) !== wanted); }
  function beginRun(state, scope) { const token={id:nextId++,epoch:state.clearEpoch}; state.runTokens[scope]=token; return token; }
  function acceptsRun(state, scope, token) { const current=state.runTokens[scope]; return !!current && current.id===token.id && token.epoch===state.clearEpoch; }
  function clearAll(state) { state.clearEpoch++; state.resultContributions=[]; state.runTokens={}; }
  function invalidateSource(state, source) {
    for(const scope of Object.keys(state.runTokens)) if(scope.endsWith(':'+source)) delete state.runTokens[scope];
  }
  function invalidateRun(state, scope) { delete state.runTokens[scope]; }
  function clearComboItem(state, assetId) {
    const id=String(assetId);
    for(const basis of BASES){
      const inputs=inputsFor(state,basis),saved=inputs.combo_targets_by_item[id];
      inputs.selected=(inputs.selected||[]).filter(value=>String(value)!==id);
      delete inputs.combo_targets_by_item[id];
      if(saved&&JSON.stringify(inputs.combo_targets)===JSON.stringify(saved)) inputs.combo_targets={};
      invalidateRun(state,`downgrade:${id}:${basis}`);
    }
    state.resultContributions=(state.resultContributions||[]).filter(entry=>
      !(entry.path==='downgrade'&&String((entry.payload||entry).anchor_asset_id)===id));
    return state.resultContributions;
  }
  function migrateSetup(data) {
    if (!data || typeof data !== 'object') throw new TypeError('invalid setup');
    const version=data.version==null?1:data.version;
    if(!Number.isInteger(version)||version<1||version>6) throw new TypeError('unsupported setup version');
    if(version===6) return JSON.parse(JSON.stringify(data));
    const legacy={};
    if(data.assets&&typeof data.assets==='object') legacy.overrides=Object.fromEntries(Object.entries(data.assets).map(([k,v])=>[String(k),String(v)]));
    if(data.selected!==undefined) legacy.selected=data.selected.map(String);
    if(data.combo_targets!==undefined) legacy.combo_targets={...data.combo_targets};
    if(data.combo_targets_by_item!==undefined) legacy.combo_targets_by_item=JSON.parse(JSON.stringify(data.combo_targets_by_item));
    legacy.ran_upgrades=!!data.ran_upgrades;
    const out={version:6,pricing_inputs:{rolimons_value:legacy}};
    for(const field of ['display_value_basis','active_generation_basis']) if(data[field]!==undefined) out[field]=data[field];
    if(data.compatibility_notice) out.compatibility_notice=String(data.compatibility_notice);
    return out;
  }
  function formatUsd(raw) {
    if (raw == null || raw === '') return '-';
    const text = String(raw);
    if (!/^-?\d+(?:\.\d+)?$/.test(text)) return '-';
    const [whole, fraction] = text.split('.');
    const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
    return '$' + grouped + '.' + (fraction || '').padEnd(2, '0');
  }
  function usdQueueTotal(entries) {
    const parse = raw => {
      const match=String(raw).match(/^(\d+)(?:\.(\d+))?$/);
      if(!match) return null;
      const frac=match[2]||'', scale=frac.length;
      return {n:BigInt(match[1])*10n**BigInt(scale)+BigInt(frac||'0'),scale};
    };
    const add=(a,b)=>{const scale=Math.max(a.scale,b.scale),m=10n**BigInt(scale);return {n:a.n*10n**BigInt(scale-a.scale)+b.n*10n**BigInt(scale-b.scale),scale};};
    const total={n:0n,scale:0}; let count=0;
    for(const entry of entries||[]){
      const g=entry&&entry.generation, pricing=g&&g.pricing;
      if(!g||g.basis!=='routility_usd'||g.unit!=='usd') continue;
      count++;
      const p=entry.payload||{},prices=pricing&&pricing.effective_prices||{};
      let offer={},robux=0;
      if(entry.path==='upgrade'){offer=p.give_ids||[];robux=p.robux_added||0;}
      else if(entry.path==='downgrade') offer={[p.anchor_asset_id]:1};
      else if(entry.path==='custom'){offer=p.offer||{};robux=p.offer_robux||0;}
      else return null;
      const counts=new Map();
      if(Array.isArray(offer)) for(const id of offer) counts.set(String(id),(counts.get(String(id))||0)+1);
      else if(offer&&typeof offer==='object') for(const [id,qty] of Object.entries(offer)) counts.set(String(id),Number(qty));
      let side={n:0n,scale:0};
      for(const [id,qty] of counts){
        const price=parse(prices[id]);if(!price||!Number.isSafeInteger(qty)||qty<1)return null;
        side=add(side,{n:price.n*BigInt(qty),scale:price.scale});
      }
      if(robux){
        const conversion=pricing.conversion||{},rate=parse(conversion.usd_per_1000);
        if(!conversion.enabled||!rate||!Number.isSafeInteger(robux)||robux<0)return null;
        side=add(side,{n:rate.n*BigInt(robux),scale:rate.scale+3});
      }
      total.n=total.n*10n**BigInt(Math.max(total.scale,side.scale)-total.scale)+side.n*10n**BigInt(Math.max(total.scale,side.scale)-side.scale);
      total.scale=Math.max(total.scale,side.scale);
    }
    if(!count)return null;
    const digits=total.n.toString().padStart(total.scale+1,'0');
    if(!total.scale)return digits;
    const whole=digits.slice(0,-total.scale),fraction=digits.slice(-total.scale).replace(/0+$/,'');
    return whole+'.'+fraction.padEnd(2,'0');
  }
  const api = {create, inputsFor, setOverride, replaceRun, visible, clearType, recipeKey, migrateSetup, formatUsd, beginRun, acceptsRun, clearAll, invalidateSource, invalidateRun, clearComboItem, usdQueueTotal};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.PricingState = api;
})(typeof window !== 'undefined' ? window : globalThis);
