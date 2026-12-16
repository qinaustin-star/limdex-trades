(function(){
  'use strict';
  let ready=false,supported=true,preserve=false,timer=null,last='',pending=Promise.resolve();
  async function request(url,method='GET',body,timeout=5000){
    const controller=new AbortController(),timeoutId=setTimeout(()=>controller.abort(),timeout);
    try{
      const response=await fetch(url,{method,signal:controller.signal,
        ...(body===undefined?{}:{headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})});
      if(!response.ok)throw new Error(`HTTP ${response.status}`);
      return await response.json();
    }finally{clearTimeout(timeoutId);}
  }
  function snapshot(){
    return {schema_version:1,setup:{version:6,pricing_inputs:state.pricing.inputs,
      display_value_basis:state.displayValueBasis,active_generation_basis:state.comboBasis},
      upgrade_basis:state.upgradeBasis,results:state.pricing.resultContributions,
      step:Number(document.querySelector('.view.active')?.id.slice(1)||1),send_view:sendView};
  }
  function flush(force=false){
    clearTimeout(timer);
    if(!ready||!supported||preserve||genBusy)return pending;
    const value=JSON.stringify(snapshot());
    if(!force&&value===last)return pending;
    last=value;
    pending=pending.catch(()=>{}).then(()=>request('/api/workspace','POST',JSON.parse(value)))
      .catch(()=>{if(last===value)last='';});
    return pending;
  }
  async function saveForUpdate(){
    if(genBusy)return 'Wait for generation to finish before restarting.';
    if(!ready||!supported)return 'The workspace is unavailable. Save your work before restarting.';
    if(preserve)return 'Restore or start a workspace before restarting.';
    // Normal autosave tolerates write failures. Restart requires a fresh acknowledgement.
    const value=JSON.stringify(snapshot());
    const write=flush(true);
    const saved=await write;
    if(saved?.ok!==true)return 'Couldn’t save your workspace. Try again.';
    if(genBusy||write!==pending||value!==JSON.stringify(snapshot()))
      return 'The workspace changed while saving. Try again.';
    return '';
  }
  function changed(event){
    if(event?.target?.closest?.('#updateArrow,#updateDialog,#updateCheck'))return;
    if(!ready||!supported)return;
    preserve=false;clearTimeout(timer);timer=setTimeout(flush,400);
  }
  globalThis.Workspace={changed,flush,saveForUpdate};
  function adoptQueue(queue){
    state.queue=queue?.queue||[];
    state.queueRevision=queue?.revision||0;
    state.pricing.queueContributions=queue?.contributions?.length?queue.contributions:state.queue;
  }
  function apply(saved,queue){
    const setup=saved?.setup||{},defaults=PricingState.create();
    for(const basis of PRICING_BASES)state.pricing.inputs[basis]={...defaults.inputs[basis],...(setup.pricing_inputs?.[basis]||{})};
    state.pricing.resultContributions=saved?.results||[];
    adoptQueue(queue);
    const entries=[...state.pricing.resultContributions,...state.pricing.queueContributions];
    contributionSeq=entries.reduce((max,x)=>Math.max(max,Number(/^c(\d+)$/.exec(x.contributionId||'')?.[1]||0)),contributionSeq);
    for(const entry of entries)if(!entry.contributionId)entry.contributionId=`c${++contributionSeq}`;
    state.results=PricingState.visible(state.pricing.resultContributions);
    state.displayValueBasis=setup.display_value_basis||state.displayValueBasis;
    setComboBasis(setup.active_generation_basis||'rolimons_value');
    setUpgradeBasis(saved?.upgrade_basis||'rolimons_value');
    state.wantUpgrades=PRICING_BASES.some(b=>state.pricing.inputs[b].ran_upgrades);
    setSendView(saved?.send_view||'cards',false);
    renderReview();renderQueue();
    show(saved?.step||1);
  }
  function configure(cfg){
    quickCfg=cfg;state.userId=cfg.app?.user_id;
    state.displayValueBasis=cfg.pricing?.display_value_basis||'rolimons_value';
    const usd=cfg.pricing?.basis_inputs?.routility_usd?.usd_options;
    if(usd)PricingState.inputsFor(state.pricing,'routility_usd').usd_options={...usd};
    $('capInput').value=cfg.trading_limits?.max_trades_sent??'';
    $('capFromFile').checked=!!cfg.trading_limits?.max_trades_from_file;
    $('recipientTopCount').value=String(cfg.filters?.exclude_top_value_count??0);
    recipientConfigReady=true;lockRecipientControl();
    setUpgradeBasis(state.upgradeBasis);updateBasisIcons();
  }
  async function inventory(){
    try{
      await loadInventory({quiet:true});syncComboSelection();renderCards();renderInv();
      if($('v4').classList.contains('active'))await loadGate();
    }catch(e){/* Existing inventory controls provide retry. */}
  }
  async function boot(){
    let cfg=JSON.parse($('startupConfig').textContent||'{}');
    try{
      if(!Object.keys(cfg).length)cfg=await request('/api/config');
      configure(cfg);
      let data;
      try{data=await request('/api/workspace');}catch(e){supported=false;return;}
      if(data.warning){preserve=true;toast(data.warning);}
      const saved=data.workspace;
      if(data.active||data.queue?.queue?.length||data.queue?.contributions?.length){
        apply(saved,data.queue);show(4);
      }else if(saved&&data.summary?.has_work){
        document.documentElement.removeAttribute('data-booting');
        const rows=['Generation setup'];
        if(data.summary.review)rows.push(`Review · ${data.summary.review} trade${data.summary.review===1?'':'s'}`);
        if(data.summary.staged)rows.push(`Send · ${data.summary.staged} staged`);
        const restore=await appConfirm(rows,[{label:'Start fresh',value:false},{label:'Restore',value:true,cls:'btn-primary'}],'Restore workspace?');
        if(restore===true){const restored=await request('/api/workspace/restore','POST',{id:saved.id});apply(restored.workspace,restored.queue);}
        else if(restore===false)await request('/api/workspace','DELETE');
        else preserve=true;
      }else if(saved)apply(saved,data.queue);
    }catch(e){preserve=true;toast('Could not restore the last workspace. Your saved copy has been kept.');}
    finally{
      document.documentElement.removeAttribute('data-booting');ready=true;last=JSON.stringify(snapshot());
      if(state.userId)void inventory();
      else{
        renderCards();renderInv();
        let attempts=0;
        const retry=setInterval(async()=>{
          if(state.userId){clearInterval(retry);return;}
          if(++attempts>=20)clearInterval(retry);
          try{
            const next=await request('/api/config');
            if(!state.userId&&next.app?.user_id){clearInterval(retry);configure(next);void inventory();}
          }catch(e){}
        },1000);
      }
    }
  }
  for(const event of ['input','change','click'])document.addEventListener(event,changed);
  for(const name of ['show','setSendView','setGenBusy']){
    const original=window[name];window[name]=function(...args){const result=original.apply(this,args);changed();return result;};
  }
  document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='hidden')void flush();});
  window.addEventListener('pagehide',()=>{void flush();});
  void boot();
})();
