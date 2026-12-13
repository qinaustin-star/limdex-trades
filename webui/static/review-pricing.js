/* Display comparisons never edit a recipe, generation source, or run settings. */
(function(root){
  'use strict';
  const button=$('reviewPricing'),status=$('reviewPricingStatus'),retry=$('reviewPricingRetry');
  const sources=['native','rolimons_value','routility_value','routility_usd'];
  const labels=['Native prices','Rolimons Value','RoUtility Value','USD'];
  const icons=['native-prices.svg','rolimons.svg','routility.png','usd.svg'];
  const cache=new Map();
  let basis='native',requested='native',flight=false,visible=[];
  const key=(trade,source=basis)=>source+'|'+trade.path+'|'+PricingState.recipeKey(trade);
  const fresh=row=>row&&(row.error||Date.now()-row.at<60000);
  function comparison(trade,native,format,usdFormat){
    if(basis==='native')return native;
    const row=cache.get(key(trade));
    const unavailable={...native,value:'—',rap:'—',overpay:'—',demand:'—'};
    if(!row||row.error)return unavailable;
    const money=basis==='routility_usd'?usdFormat:format;
    return {...native,value:[row.give.amount,row.get.amount].map(v=>v==null?'—':money(v)).join(' → '),
      rap:[row.give_rap,row.get_rap].map(v=>v==null?'—':format(v)).join(' → '),
      overpay:row.overpay??'—',demand:row.demand??'—'};
  }
  function updateButton(){
    const index=sources.indexOf(basis);button.value=requested;
    StableDOM.render(button,`<img class="source-icon" src="/static/${icons[index]}" alt="" width="13" height="13"><span>${labels[index]}</span>`);
    button.setAttribute('aria-label',`Review prices: ${labels[index]}. Activate to show ${labels[(sources.indexOf(requested)+1)%labels.length]}.`);
    button.setAttribute('aria-busy',String(requested!==basis));
  }
  function commit(){
    if(requested==='native'||visible.every(trade=>fresh(cache.get(key(trade,requested))))){
      const changed=basis!==requested;basis=requested;updateButton();if(changed)spinSource('reviewPricing');
    }else updateButton();
  }
  function updateStatus(){
    const failed=requested!=='native'&&visible.some(trade=>cache.get(key(trade,requested))?.error);
    const pending=requested!=='native'&&visible.some(trade=>!fresh(cache.get(key(trade,requested))));
    const stale=basis!=='native'&&visible.some(trade=>cache.get(key(trade))?.stale);
    status.textContent=failed?'Prices unavailable':pending?'Loading prices\u2026':stale?'Cached prices':'';
    status.hidden=!status.textContent;retry.hidden=!failed;
  }
  function ensure(rows){visible=rows.map(row=>row.trade);updateStatus();queueMicrotask(load);}
  async function load(){
    if(flight||requested==='native')return;
    const source=requested,batch=visible.filter(trade=>!fresh(cache.get(key(trade,source)))).slice(0,100);
    if(!batch.length)return;
    const keys=batch.map(trade=>key(trade,source));flight=true;
    try{
      const response=await fetch('/api/review/compare',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({basis:source,entries:batch.map(({path,payload})=>({path,payload}))})});
      if(!response.ok)throw new Error('comparison unavailable');
      const data=await response.json();
      if(data.basis!==source||!Array.isArray(data.rows)||data.rows.length!==batch.length)throw new Error('invalid comparison');
      data.rows.forEach((row,index)=>cache.set(keys[index],{...row,at:Date.now(),stale:!!data.stale}));
    }catch{keys.forEach(key=>cache.set(key,{error:true}));}
    finally{flight=false;commit();renderReview();}
  }
  button.addEventListener('click',()=>{
    requested=sources[(sources.indexOf(requested)+1)%sources.length];commit();renderReview();
  });
  retry.addEventListener('click',()=>{for(const [id,row] of cache)if(row.error)cache.delete(id);renderReview();});
  root.ReviewPricing={comparison,ensure,label:()=>basis==='routility_usd'?'USD':'Value',formatDemand:raw=>basis==='native'||basis==='rolimons_value'?ItemMarket.averageDemand(raw):raw};
})(globalThis);
