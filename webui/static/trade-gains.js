/* Read-only gain comparisons shared by Matches and Sending. */
(function(root){
  'use strict';
  const sources=['native','rolimons_value','routility_value','routility_usd'];
  const labels=['Native prices','Rolimons Value','RoUtility Value','USD'];
  const icons=['native-prices.svg','rolimons.svg','routility.png','usd.svg'];
  function decimal(raw){
    if(raw==null||typeof raw==='boolean')return null;
    const match=String(raw).match(/^(\d{1,30})(?:\.(\d{1,24}))?$/);
    return match?{n:BigInt(match[1]+(match[2]||'')),scale:(match[2]||'').length}:null;
  }
  function exact(n,scale){
    const digits=n.toString().padStart(scale+1,'0');
    return scale?digits.slice(0,-scale)+'.'+digits.slice(-scale):digits;
  }
  function money(value){
    const [whole,fraction]=PricingState.formatUsd(value).split('.');
    return fraction==null?whole:whole+'.'+fraction.replace(/0+$/,'').padEnd(2,'0');
  }
  function sum(pairs,price,robux=0){
    const rows=pairs.map(([id,qty])=>({value:decimal(price(id)),qty:BigInt(qty)}));
    if(rows.some(row=>!row.value))return null;
    rows.push({value:decimal(robux),qty:1n});
    const scale=Math.max(...rows.map(row=>row.value.scale));
    return exact(rows.reduce((n,row)=>n+row.value.n*10n**BigInt(scale-row.value.scale)*row.qty,0n),scale);
  }
  function difference(give,get,usd=false){
    const a=decimal(give),b=decimal(get);if(!a||!b)return {text:'—',percent:null,kind:'unavailable'};
    const scale=Math.max(a.scale,b.scale),x=a.n*10n**BigInt(scale-a.scale),y=b.n*10n**BigInt(scale-b.scale),delta=y-x,abs=delta<0n?-delta:delta;
    // Round the percentage from exact integers; never turn an unavailable/zero base into 0%.
    const hundredths=x?(abs*10000n+x/2n)/x:null;
    const sign=delta>0n?'+':delta<0n?'−':'';
    return {text:sign+(usd?money(exact(abs,scale)):fmt(exact(abs,scale))),
      percent:hundredths==null?null:sign+exact(hundredths,2)+'%',kind:delta>0n?'gain':delta<0n?'loss':'even'};
  }
  function native(entry,item){
    const p=entry.pricing,r=entry.review,s=TradeCellUI.sides(entry),basis=p?.display_basis||entry.generation?.basis||'rolimons_value',usd=basis==='routility_usd';
    const value=id=>{const row=item(id);return row.effective_value??(row.value===-1||row.value==='-1'?row.rap:row.value);};
    const give=p?p.offer_display_value:r?(entry.path==='downgrade'?r.anchor_value:r.give_value):usd?null:sum(s.offer,value,s.offRobux);
    const get=p?p.request_display_value:r?(entry.path==='downgrade'?r.total_value:r.get_value):usd?null:sum(s.request,value,s.reqRobux);
    return {basis,give,get};
  }
  function badge(label,icon,give,get,usd){
    const result=difference(give,get,usd),amount=v=>v==null?'Unavailable':usd?PricingState.formatUsd(v):fmt(v);
    const detail=`${label}: give ${amount(give)}, get ${amount(get)}. Net ${result.text}${result.percent==null?'':', '+result.percent+' of give'}.`;
    return `<span class="trade-gain ${result.kind}" data-gain="${esc(label.toLowerCase())}" tabindex="0" title="${esc(detail)}" aria-label="${esc(detail)}"><img src="/static/${icon}" alt="" width="14" height="14"><b>${esc(result.text)}</b>${result.percent==null?'':`<small>(${esc(result.percent)})</small>`}</span>`;
  }
  function badges(value){
    const usd=value.basis==='routility_usd',icon=usd?'usd.svg':value.basis==='routility_value'?'routility.png':'rolimons.svg';
    const label=usd?'USD':value.basis==='routility_value'?'RoUtility Value':'Rolimons Value';
    return `<div class="trade-gains">${badge(label,icon,value.give,value.get,usd)}</div>`;
  }
  function create(toolbar,id,onChange){
    const button=document.createElement('button');button.type='button';button.id=id;button.className='btn btn-ghost source-button trade-price-source';
    button.title='Display prices only; sending rules stay the same';
    const status=document.createElement('span');status.className='trade-price-status';status.setAttribute('role','status');status.hidden=true;
    const retry=document.createElement('button');retry.type='button';retry.className='btn btn-ghost trade-price-retry';retry.textContent='Retry prices';retry.hidden=true;
    toolbar.querySelector('input').after(button,status,retry);
    let basis='native',requested='native',scope,generation=0,flight=false,visible=[];const cache=new Map();
    const key=(source,entry)=>source+'|'+PricingState.recipeKey(entry),fresh=row=>row&&(row.error||Date.now()-row.at<60000);
    function update(){
      const index=sources.indexOf(basis);button.value=requested;
      StableDOM.render(button,`<img class="source-icon" src="/static/${icons[index]}" alt="" width="13" height="13"><span>${labels[index]}</span>`);
      button.setAttribute('aria-label',`Sending prices: ${labels[index]}. Activate to show ${labels[(sources.indexOf(requested)+1)%4]}.`);
      button.setAttribute('aria-busy',String(requested!==basis));
    }
    function commit(){
      if(requested==='native'||visible.every(entry=>fresh(cache.get(key(requested,entry))))){const changed=basis!==requested;basis=requested;update();if(changed)spinSource(id);}
      else update();
    }
    function needed(){return requested==='native'?[]:visible.filter(entry=>!fresh(cache.get(key(requested,entry)))).slice(0,100);}
    function feedback(){
      const failed=requested!=='native'&&visible.some(entry=>cache.get(key(requested,entry))?.error),stale=basis!=='native'&&visible.some(entry=>cache.get(key(basis,entry))?.stale);
      status.textContent=failed?'Prices unavailable':needed().length?'Loading prices\u2026':stale?'Cached prices':'';status.hidden=!status.textContent;retry.hidden=!failed;
    }
    async function load(){
      if(flight)return;const entries=needed();if(!entries.length)return;
      const source=requested,version=generation;flight=true;
      try{
        const response=await fetch('/api/review/compare',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({basis:source,entries:entries.map(({path,payload})=>({path,payload}))})});
        if(!response.ok)throw new Error();const data=await response.json();if(version!==generation)return;
        if(data.basis!==source||!Array.isArray(data.rows)||data.rows.length!==entries.length)throw new Error();
        data.rows.forEach((row,index)=>cache.set(key(source,entries[index]),{...row,at:Date.now(),stale:!!data.stale}));
      }catch{if(version===generation)entries.forEach(entry=>cache.set(key(source,entry),{error:true}));}
      finally{flight=false;commit();onChange();}
    }
    button.onclick=()=>{requested=sources[(sources.indexOf(requested)+1)%4];commit();onChange();};
    retry.onclick=()=>{for(const [id,row] of cache)if(row.error)cache.delete(id);onChange();};update();
    return {ensure(entries,run){
      if(scope!==run){scope=run;generation++;cache.clear();}
      visible=[...new Map(entries.map(entry=>[PricingState.recipeKey(entry),entry])).values()];feedback();queueMicrotask(load);
    },view(entry,frozen){
      if(basis==='native')return frozen;
      const row=cache.get(key(basis,entry));return {basis,give:row?.give?.amount,get:row?.get?.amount};
    }};
  }

  root.TradeGains={native,difference,badges,create};
})(globalThis);
