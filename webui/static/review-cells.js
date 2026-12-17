/* Financial comparisons remain visible in every paged Review cell. */
(function(root){
  "use strict";
  const host=$("reviewList"),scroller=$("reviewScroll");
  if(!host)return;
  const icons={more:'<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="19" cy="12" r="1.4"/></svg>',
    edit:'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 5 4 4M4 20l4-1L20 7a2.8 2.8 0 0 0-4-4L4 15z"/></svg>',
    copy:'<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M15 8V4H4v11h4"/></svg>',
    remove:'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg>'};
  const menu=document.createElement('div');menu.id='reviewContextMenu';menu.className='queue-action-menu';menu.hidden=true;
  menu.setAttribute('role','menu');menu.setAttribute('aria-label','Review trade actions');
  menu.innerHTML=`<button type="button" role="menuitem" data-action="edit">${icons.edit}Edit</button><button type="button" role="menuitem" data-action="copy">${icons.copy}Duplicate</button><button type="button" role="menuitem" data-action="up">↑ Move up</button><button type="button" role="menuitem" data-action="down">↓ Move down</button><button type="button" role="menuitem" data-action="remove">${icons.remove}Remove</button>`;
  document.body.append(menu);
  const notice=document.createElement('div');notice.className='queue-notice';notice.id='reviewNotice';notice.hidden=true;
  notice.innerHTML='<span role="status" aria-live="polite"></span><button type="button" class="btn btn-ghost" hidden>Undo</button>';
  scroller.after(notice);
  let inventory=new Map(),reviewNames=new Map(),itemRecords=new Map(),visibleItems=[],context=null,undo=null,thumbnailFlight=false;
  const thumbnailAttempts=new Set();
  let drag=null,pageAfter=null,scopeRows=null,scopeId=0;
  const recipe=trade=>PricingState.recipeKey(trade);
  function move(key,before){
    if(key===before)return;
    const all=state.pricing.resultContributions,moved=all.filter(trade=>recipe(trade)===key);
    if(!moved.length)return;
    const remaining=all.filter(trade=>recipe(trade)!==key),position=before==null?-1:remaining.findIndex(trade=>recipe(trade)===before);
    remaining.splice(position<0?remaining.length:position,0,...moved);
    state.pricing.resultContributions=remaining;state.results=PricingState.visible(remaining);render();ReviewList.reveal(state.results.find(trade=>recipe(trade)===key));
  }
  function moveOne(trade,delta){
    const index=state.results.indexOf(trade),target=index+delta;if(target<0||target>=state.results.length)return;
    const before=delta<0?state.results[target]:state.results[target+1];move(recipe(trade),before?recipe(before):null);
  }
  function cached(formatter){
    const values=new Map(),negativeZero=Symbol();
    return value=>{const key=Object.is(value,-0)?negativeZero:value;if(!values.has(key))values.set(key,formatter(value));return values.get(key);};
  }
  function item(id,trade){
    id=String(id);
    if(!trade&&itemRecords.has(id))return itemRecords.get(id);
    const owned=inventory.get(id),metadata=ReviewList.item(id),saved=trade?.reviewItems?.[id],catalog=state.pricingCatalog?.[id];
    const result={...metadata,...owned,...saved,id,asset_id:id};
    result.name=saved?.name||owned?.name||metadata?.name||reviewNames.get(id)||catalog?.name||'Item '+id;
    result.image_url=owned?.image_url||metadata?.image_url||saved?.image_url||'';
    itemRecords.set(id,result);
    return result;
  }
  function shortNumber(full){
    if(full.length<=13)return full;
    const numeric=Number(full.replace(/[$,\s%]/g,''));
    if(!Number.isFinite(numeric))return full;
    return (full.includes('$')?'$':'')+numeric.toLocaleString(undefined,{notation:'compact',maximumSignificantDigits:4})+(full.endsWith('%')?'%':'');
  }
  function metric(label,full){
    const values=full.split(' \u2192 '),display=values.length===2?
      `<span>${esc(shortNumber(values[0]))}</span><span class="review-stat-arrow" aria-hidden="true">&#8594;</span><span>${esc(shortNumber(values[1]))}</span>`:
      `<span class="review-stat-empty">${esc(full)}</span>`;
    return `<div class="review-stat" data-stat="${label.toLowerCase()}" tabindex="0" title="${esc(label+': '+full)}" aria-label="${esc(label+': '+full)}"><dt>${label}</dt><dd>${display}</dd></div>`;
  }
  function render(){
    if(drag?.deferRender(render))return;
    inventory=reviewInventoryIndex();
    const format=cached(fmt),usdFormat=cached(PricingState.formatUsd),rows=ReviewList.window(state.results,inventory,format,usdFormat);
    pageAfter=rows.length?state.results[rows[rows.length-1].index+1]:null;
    visibleItems=[];
    reviewNames=new Map();itemRecords=new Map();
    for(const {trade} of rows){
      const p=trade.payload||{},r=trade.review||{};
      const named=trade.path==='upgrade'?[[p.get_id,r.get_name],...(p.give_ids||[]).map((id,index)=>[id,r.give_names?.[index]])]:
        trade.path==='downgrade'?[[p.anchor_asset_id,r.base_name],...(p.item_ids||[]).map((id,index)=>[id,r.item_names?.[index]])]:[];
      for(const [id,name] of named)if(id!=null&&name)reviewNames.set(String(id),name);
    }
    if(context&&!rows.some(row=>row.trade.contributionId===context.id))closeMenu();
    StableDOM.render(host,rows.map(({trade,index})=>{
      const native=reviewComparison(trade,inventory,format,usdFormat),
        comparison=root.ReviewPricing?ReviewPricing.comparison(trade,native,format,usdFormat):native,s=TradeCellUI.sides(trade),
        demand=root.ReviewPricing?ReviewPricing.formatDemand(comparison.demand):ItemMarket.averageDemand(comparison.demand);
      const ids=[...new Set([...s.offer,...s.request].map(([id])=>String(id)))];visibleItems.push(...ids);
      return `<article class="loop-row review-cell trade-row" data-trade-key="${esc(recipe(trade))}" data-review-index="${index}" data-render-key="review-${esc(trade.contributionId||String(index))}" role="listitem" tabindex="0" aria-keyshortcuts="Enter Control+d Alt+ArrowUp Alt+ArrowDown Shift+F10" aria-label="Review trade ${index+1}" aria-posinset="${index+1}" aria-setsize="${state.results.length}">
        <div class="review-cell-heading"><span class="loop-grip" aria-hidden="true"><svg viewBox="0 0 12 20"><path d="M3 5h.01M9 5h.01M3 10h.01M9 10h.01M3 15h.01M9 15h.01"/></svg></span><span class="loop-position tline">${index+1}</span>${pathBadge(trade.path)}${sourceIcon(trade)}
          <input class="rn review-title" type="text" name="trade-name-${index+1}" autocomplete="off" value="${esc(trade.group_name??'Trade '+(index+1))}" title="${esc(trade.group_name??'Trade '+(index+1))}" aria-label="Trade ${index+1} name" data-review-name>
          <button type="button" class="queue-menu-trigger" data-review-actions aria-label="Actions for Review trade ${index+1}" aria-haspopup="menu" aria-controls="reviewContextMenu" aria-expanded="${context?.id===trade.contributionId}">${icons.more}</button></div>
        ${TradeCellUI.preview(trade,id=>item(id,trade),{itemBadges:true})}
        <div class="review-summary"><dl class="review-cell-stats">${metric(root.ReviewPricing?.label()||'Value',comparison.value)}${metric('RAP',comparison.rap)}</dl>
        <div class="review-cell-footer"><span class="review-fact" title="${esc('Overpay: '+comparison.overpay)}"><span>Overpay</span><b data-stat="overpay">${esc(shortNumber(comparison.overpay))}</b></span>
          <span class="review-fact" title="${esc('Average demand: '+demand)}"><span>Avg demand</span><b data-stat="demand">${esc(shortNumber(demand))}</b></span></div></div></article>`;
    }).join('')||`<div class="review-empty" ${$("reviewSearch").value.trim()?'id="reviewNoMatch"':''}>${emptyState($("reviewSearch").value.trim()?'No matches':'No trades generated')}</div>`);
    visibleItems=[...new Set(visibleItems)];
    renderGenerationInfo('review',state.results.map(trade=>trade.generation));
    info.refresh();hydrateThumbnails();
    root.ReviewPricing?.ensure(rows);
    ReviewList.fit();
  }
  async function hydrateThumbnails(){
    if(thumbnailFlight)return;
    const ids=visibleItems.filter(id=>!item(id).image_url&&!thumbnailAttempts.has(id)).slice(0,100);
    if(!ids.length)return;
    ids.forEach(id=>thumbnailAttempts.add(id));thumbnailFlight=true;
    try{
      const response=await fetch('/api/catalog/lookup',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids})});
      if(!response.ok)return;
      const data=await response.json();ReviewList.mergeItems(data.rows||[]);
      if(data.item_badges)state.itemBadgeMap={...state.itemBadgeMap,...data.item_badges};
      render();
    }catch{ /* Named and focusable placeholders remain available offline. */ }
    finally{thumbnailFlight=false;hydrateThumbnails();}
  }
  function rowTrade(row){return state.results[Number(row?.dataset.reviewIndex)];}
  function closeMenu(restore=false){
    const previous=context;context=null;menu.hidden=true;
    previous?.trigger?.setAttribute('aria-expanded','false');
    if(restore&&previous?.trigger?.isConnected)previous.trigger.focus({preventScroll:true});
  }
  function openMenu(row,x,y,alignRight=false){
    const trade=rowTrade(row);if(!trade)return;
    info.hide();closeMenu();
    const trigger=row.querySelector('[data-review-actions]');context={id:trade.contributionId,trade,trigger};
    const index=state.results.indexOf(trade),filtered=Boolean($('reviewSearch').value.trim());
    menu.querySelector('[data-action=up]').disabled=filtered||index===0;
    menu.querySelector('[data-action=down]').disabled=filtered||index>=state.results.length-1;
    trigger.setAttribute('aria-expanded','true');menu.hidden=false;
    const box=menu.getBoundingClientRect();
    menu.style.left=Math.max(8,Math.min(alignRight?x-box.width:x,innerWidth-box.width-8))+'px';
    menu.style.top=Math.max(8,Math.min(y,innerHeight-box.height-8))+'px';
    menu.querySelector('button').focus({preventScroll:true});
  }
  function openEditor(trade,copy=false){
    info.hide();addCustomTrade(copy?{...trade,contributionId:null}:trade);
    $('customModal').setAttribute('data-review-edit','true');
    if(copy)$('cName').value=(trade.group_name||'Trade')+' copy';
  }
  function message(text,restore=null){
    undo=restore;notice.hidden=false;notice.querySelector('span').textContent=text;notice.querySelector('button').hidden=!restore;
  }
  function remove(trade){
    const before=state.pricing.resultContributions.slice();removeResult(trade.contributionId);
    const after=state.pricing.resultContributions;
    render();
    message('Trade removed',()=>{
      if(state.pricing.resultContributions!==after){message('Review changed. Undo is no longer available.');return;}
      state.pricing.resultContributions=before;state.results=PricingState.visible(before);render();ReviewList.reveal(trade);message('Trade restored');
    });
    $('reviewSearch').focus({preventScroll:true});
  }
  const info=TradeCellUI.attachInfo(host,'reviewItemInfo',id=>item(id));
  drag=TradeLoopDrag.attach(host,{scroller,scrollInsetTop:6,
    scope(){if(scopeRows!==state.results){scopeRows=state.results;scopeId++;}return scopeId+'|'+$('reviewSearch').value+'|'+(pageAfter?.contributionId||'');},
    disabled:()=>Boolean($('reviewSearch').value.trim()),
    onDrop(key,before,copy){const trade=state.results.find(trade=>recipe(trade)===key);if(copy&&trade)openEditor(trade,true);else move(key,before??(pageAfter?recipe(pageAfter):null));},
    onKey(key,event){if(event.altKey&&['ArrowUp','ArrowDown'].includes(event.key)&&!$('reviewSearch').value.trim()){
      event.preventDefault();const trade=state.results.find(trade=>recipe(trade)===key);if(trade)moveOne(trade,event.key==='ArrowUp'?-1:1);
    }}
  });
  host.addEventListener('input',event=>{
    if(!event.target.matches('[data-review-name]'))return;
    const trade=rowTrade(event.target.closest('.review-cell'));if(trade)editResultName(trade.contributionId,event.target.value);
    event.target.title=event.target.value;
  });
  host.addEventListener('click',event=>{
    const trigger=event.target.closest('[data-review-actions]');if(!trigger)return;
    const row=trigger.closest('.review-cell');if(context?.trigger===trigger){closeMenu(true);return;}
    const rect=trigger.getBoundingClientRect();openMenu(row,rect.right,rect.bottom+4,true);
  });
  host.addEventListener('contextmenu',event=>{const row=event.target.closest('.review-cell');if(row){event.preventDefault();openMenu(row,event.clientX,event.clientY);}});
  host.addEventListener('keydown',event=>{
    const row=event.target.closest('.review-cell');if(!row)return;
    if(event.key==='ContextMenu'||event.shiftKey&&event.key==='F10'){
      event.preventDefault();const rect=row.getBoundingClientRect();openMenu(row,rect.left+24,rect.top+24);
    }else if(event.key==='Enter'&&event.target===row){event.preventDefault();openEditor(rowTrade(row));}
    else if(event.target===row&&event.ctrlKey&&!event.altKey&&!event.shiftKey&&event.key.toLowerCase()==='d'){
      event.preventDefault();openEditor(rowTrade(row),true);
    }
  });
  menu.addEventListener('click',event=>{
    const button=event.target.closest('button'),previous=context;if(!button||!previous)return;
    const trade=state.results.find(trade=>trade.contributionId===previous.id);closeMenu(true);if(!trade)return;
    if(button.disabled)return;
    if(button.dataset.action==='remove')remove(trade);
    else if(['up','down'].includes(button.dataset.action))moveOne(trade,button.dataset.action==='up'?-1:1);
    else openEditor(trade,button.dataset.action==='copy');
  });
  menu.addEventListener('keydown',event=>{
    if(event.key==='Escape'){event.preventDefault();event.stopPropagation();closeMenu(true);return;}
    if(event.key==='Tab'){closeMenu(true);return;}
    if(!['ArrowDown','ArrowUp','Home','End'].includes(event.key))return;
    event.preventDefault();const buttons=[...menu.querySelectorAll('button:not(:disabled)')];
    let next=buttons.indexOf(document.activeElement)+(event.key==='ArrowDown'?1:-1);
    if(event.key==='Home')next=0;if(event.key==='End')next=buttons.length-1;
    buttons[(next+buttons.length)%buttons.length].focus();
  });
  notice.querySelector('button').onclick=()=>{const action=undo;if(action){undo=null;action();}};
  document.addEventListener('pointerdown',event=>{if(!menu.contains(event.target)&&!event.target.closest('[data-review-actions]'))closeMenu();});
  scroller.addEventListener('scroll',()=>closeMenu(),{passive:true});
  window.addEventListener('resize',()=>closeMenu());window.addEventListener('blur',()=>closeMenu());
  root.ReviewCells={render,hideOverlays(){info.hide();closeMenu();}};
  render();
})(globalThis);
