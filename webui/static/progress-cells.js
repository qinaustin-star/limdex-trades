/* Bounded, read-only views over the frozen execution snapshot. */
(function(root){
  'use strict';
  const host=$('cellsGrid'),pane=$('cardsView');if(!host)return;
  const toolbar=document.createElement('div');toolbar.className='progress-toolbar';
  toolbar.innerHTML='<input type="search" name="progress-search" maxlength="200" autocomplete="off" aria-label="Search all Progress recipients and trades" placeholder="Search recipients or trades">'+
    '<span class="queued-count" data-recipient-count role="status" aria-live="polite"></span>'+
    '<span role="status" data-pricing-status hidden></span><button type="button" class="btn btn-ghost" data-retry hidden>Retry previews</button>'+
    '<nav class="queue-paging" aria-label="Progress recipient pages"><span class="sr-only" data-range role="status"></span><button type="button" data-prev aria-label="Previous recipients">‹</button><button type="button" data-next aria-label="Next recipients">›</button></nav>';
  host.before(toolbar);
  const search=toolbar.querySelector('input'),count=toolbar.querySelector('[data-recipient-count]'),
    range=toolbar.querySelector('[data-range]'),prev=toolbar.querySelector('[data-prev]'),next=toolbar.querySelector('[data-next]'),
    message=toolbar.querySelector('[data-pricing-status]'),retry=toolbar.querySelector('[data-retry]');
  let snapshot=null,run,recipes={},ready=false,loading=false,error=false,page=0,follow=true,visibleIds=[];
  let expectedScroll=null,lastAnchor=null,visibleEntries=[],displayNames=new Map();
  const prices=TradeGains.create(toolbar,'sendingPrices',paint);
  $('sendingPrices').after(count);
  const expanded=new Map(),reasonOpen=new Set(),metadata=new Map(),attempted=new Set();
  function item(id,entry){
    id=String(id);
    const owned=state.inv.find(row=>String(row.asset_id)===id),saved=entry?.reviewItems?.[id];
    const value={...owned,...saved,...metadata.get(id),id,asset_id:id};
    value.name=saved?.name||owned?.name||metadata.get(id)?.name||'Item '+id;
    value.image_url=metadata.get(id)?.image_url||owned?.image_url||saved?.image_url||'';
    return value;
  }
  const info=TradeCellUI.attachInfo(host,'progressItemInfo',id=>item(id));
  async function loadRecipes(){
    if(loading||ready||error||run==null||!snapshot?.cells.length)return;
    const requestedRun=run;loading=true;paint();
    try{
      const response=await fetch('/api/send/recipes');if(!response.ok)throw new Error();
      const data=await response.json();
      if(requestedRun!==run)return;
      if(data.run_id!==requestedRun||!data.recipes||typeof data.recipes!=='object')throw new Error();
      recipes=data.recipes;ready=true;
      for(const entry of Object.values(recipes))for(const [id,row] of Object.entries(entry.reviewItems||{}))metadata.set(id,{...metadata.get(id),...row});
    }catch{if(requestedRun===run)error=true;}
    finally{if(requestedRun===run){loading=false;paint();}}
  }
  async function hydrate(){
    const ids=visibleIds.filter(id=>!item(id).image_url&&!attempted.has(id)).slice(0,100);
    if(!ids.length)return;ids.forEach(id=>attempted.add(id));
    const requestedRun=run;
    try{
      const response=await fetch('/api/catalog/lookup',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids})});
      if(!response.ok)return;const data=await response.json();
      if(requestedRun!==run)return;
      for(const row of data.rows||[])metadata.set(String(row.id),{...metadata.get(String(row.id)),...row});
      if(data.item_badges)state.itemBadgeMap={...state.itemBadgeMap,...data.item_badges};
      paint();
    }catch{ /* The named item placeholders remain usable offline. */ }
  }
  function counts(trades){
    const groups=new Map();
    for(const trade of trades){const status=trade.status==='dryrun'?'dry run':trade.status==='dim'?'stopped':trade.status;
      groups.set(status,(groups.get(status)||0)+1);}
    return ['queued','sent','dry run','failed','skipped','stopped'].filter(status=>groups.has(status))
      .map(status=>`${groups.get(status)} ${status}`).join(' · ')||'0 queued';
  }
  function scrollTo(top){
    if(Math.abs(pane.scrollTop-top)<1)return;
    pane.scrollTop=top;expectedScroll=pane.scrollTop;
  }
  function pause(){follow=false;lastAnchor=null;expectedScroll=null;}
  function resume(){
    if(search.value.trim())return;
    follow=true;lastAnchor=null;paint();
  }
  function trackCurrent(){
    if(!follow||search.value.trim())return;
    const current=host.querySelector('.progress-recipient.active');
    if(!current||lastAnchor===current.dataset.renderKey)return;
    lastAnchor=current.dataset.renderKey;
    const rect=current.getBoundingClientRect(),view=pane.getBoundingClientRect(),top=view.top+toolbar.offsetHeight+8;
    if(rect.top<top||rect.top>view.bottom-60)scrollTo(pane.scrollTop+rect.top-top);
  }
  function offer(trade,index,user){
    const entry=Object.hasOwn(recipes,trade.name)?recipes[trade.name]:null;
    const status=Object.hasOwn(ST_LABEL,trade.status)?trade.status:'queued';
    if(entry){const sides=TradeCellUI.sides(entry);visibleIds.push(...sides.offer.map(([id])=>id),...sides.request.map(([id])=>id));visibleEntries.push(entry);}
    const detail=String(trade.detail||''),reasonKey=user+'|'+index,name=displayNames.get(trade.name)||TradeCellUI.displayName(trade.name),
      origin=entry?.generation?.basis||entry?.pricing?.display_basis,parts=TradeCellUI.nameParts(trade.name);
    const reason=detail.length>95?`<details class="progress-reason" data-reason="${esc(reasonKey)}" ${reasonOpen.has(reasonKey)?'open':''}><summary>${esc(detail.slice(0,90))}…</summary><p>${esc(detail)}</p></details>`:
      detail?`<p class="progress-detail">${esc(detail)}</p>`:'';
    return `<article class="loop-row progress-offer" data-render-key="offer-${esc(user)}-${index}" aria-label="Trade ${index+1}: ${esc(name)}">
      <div class="progress-offer-heading"><span class="loop-position">${index+1}</span>${sourceIcon({generation:{basis:origin}})}<span class="queue-name" title="${esc(name)}"><span class="trade-name-text">${esc(parts.base)}</span>${parts.suffix?`<span class="trade-name-source">${esc(parts.suffix)}</span>`:''}</span><span class="badge-st st-${status}">${ST_LABEL[status]}</span></div>
      ${entry?TradeCellUI.preview(entry,id=>item(id,entry),{itemBadges:true})+TradeGains.badges(prices.view(entry,TradeGains.native(entry,id=>item(id,entry)))):`<p class="progress-description">${esc(trade.desc||'Trade preview unavailable')}</p>`}${reason}</article>`;
  }
  function paint(){
    if(!snapshot)return;
    const terms=search.value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
    const all=snapshot.cells.map((cell,index)=>({cell,index}));
    const filtered=terms.length?all.filter(({cell})=>{
      const text=[cell.username,cell.user_id,...cell.trades.flatMap(trade=>[trade.name,displayNames.get(trade.name),trade.desc])].join(' ').toLocaleLowerCase();
      return terms.every(term=>text.includes(term));
    }):all;
    const pages=Math.max(1,Math.ceil(filtered.length/6));
    if(follow&&!terms.length){
      let anchor=filtered.findIndex(({cell})=>cell.state==='active');
      if(anchor<0)anchor=filtered.findIndex(({cell})=>cell.state==='queued');
      if(anchor<0&&filtered.length)anchor=filtered.length-1;
      page=Math.max(0,Math.floor(anchor/6));
    }
    page=Math.min(page,pages-1);
    const from=page*6,visible=filtered.slice(from,from+6);visibleIds=[];visibleEntries=[];
    count.textContent=terms.length?`${filtered.length.toLocaleString()} / ${all.length.toLocaleString()}`:all.length.toLocaleString();
    count.setAttribute('aria-label',terms.length?`${filtered.length.toLocaleString()} matching recipients out of ${all.length.toLocaleString()}`:`${all.length.toLocaleString()} recipients`);
    range.textContent=filtered.length?`${from+1}–${from+visible.length} of ${filtered.length.toLocaleString()}`:'0 recipients';
    prev.disabled=page===0;next.disabled=page>=pages-1;
    message.hidden=!loading&&!error;message.textContent=error?'Previews unavailable':'Loading previews…';retry.hidden=!error;
    toolbar.hidden=!snapshot.cells.length;
    if(!visible.length&&!terms.length&&PreparationUI.active(snapshot)){PreparationUI.render(host,snapshot);return;}
    StableDOM.render(host,visible.map(({cell,index})=>{
      const all=cell.trades,open=expanded.has(cell.user_id),offerPages=Math.max(1,Math.ceil(all.length/12));
      const active=all.findIndex(trade=>['sending','retry'].includes(trade.status));
      const queued=all.findIndex(trade=>trade.status==='queued');
      const offerPage=Math.min(expanded.get(cell.user_id)||0,offerPages-1),
        start=open?offerPage*12:active>=0?active:queued>=0?queued:Math.max(0,all.length-1),
        end=Math.min(all.length,start+(open?12:1));
      const indexes=Array.from({length:end-start},(_,i)=>start+i);
      if(open&&active>=0&&!indexes.includes(active))indexes.push(active);
      const avatar=snapshot.avatars?.[cell.user_id],stateClass=cell.state==='active'?'active':'';
      return `<section class="progress-recipient ${stateClass} ${open?'expanded':''}" data-render-key="recipient-${esc(cell.user_id)}" aria-label="Recipient ${index+1}: ${esc(cell.username)}">
        <div class="progress-person"><span class="loop-position">#${index+1}</span><div class="progress-avatar">${avatar?`<img src="${esc(img(avatar))}" alt="" width="30" height="30">`:''}</div>
          <div class="progress-person-name"><b title="${esc(cell.username)}">${esc(cell.username)}</b><span>Oldest item ${Number(cell.oldest_days).toFixed(1)} days</span></div>
          <span class="progress-counts" title="${esc(counts(all))}">${esc(counts(all))}</span>
          ${all.length>1?`<button type="button" class="progress-expand-toggle" data-expand="${esc(cell.user_id)}" aria-expanded="${open}" aria-controls="progress-offers-${esc(cell.user_id)}" aria-label="${open?'Show fewer trades':`Show all ${all.length.toLocaleString()} trades`}" title="${open?'Show fewer trades':`Show all ${all.length.toLocaleString()} trades`}"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 7.5 5 5 5-5"/></svg></button>`:'<span class="progress-expand-space" aria-hidden="true"></span>'}</div>
        <div class="progress-offers ${indexes.length===1?'single-offer':''}" id="progress-offers-${esc(cell.user_id)}">${indexes.map(i=>offer(all[i],i,cell.user_id)).join('')}</div>
        ${open&&offerPages>1?`<nav class="queue-paging progress-trade-pages" aria-label="Trade pages for ${esc(cell.username)}"><span>${start+1}–${end} of ${all.length}</span><button type="button" data-offer-prev="${esc(cell.user_id)}" aria-label="Previous trades for ${esc(cell.username)}" ${offerPage===0?'disabled':''}>‹</button><button type="button" data-offer-next="${esc(cell.user_id)}" aria-label="Next trades for ${esc(cell.username)}" ${offerPage>=offerPages-1?'disabled':''}>›</button></nav>`:''}</section>`;
    }).join('')||`<div class="progress-empty">${esc(terms.length?'No matching recipients':snapshot.phase==='idle'?'Prepare a run to find recipients':snapshot.phase==='done'?'No recipient matches':snapshot.summary||'Finding recipient matches…')}</div>`);
    visibleIds=[...new Set(visibleIds)];info.refresh();prices.ensure(visibleEntries,run);queueMicrotask(hydrate);
    queueMicrotask(trackCurrent);
  }
  host.addEventListener('click',event=>{
    const summary=event.target.closest('[data-reason] > summary');
    if(summary){
      pause();
      event.preventDefault();const detail=summary.parentElement;detail.open=!detail.open;
      detail.open?reasonOpen.add(detail.dataset.reason):reasonOpen.delete(detail.dataset.reason);return;
    }
    const button=event.target.closest('button');if(!button)return;
    if(button.dataset.expand){const id=button.dataset.expand;expanded.has(id)?expanded.delete(id):expanded.set(id,0);}
    else if(button.dataset.offerPrev){const id=button.dataset.offerPrev;expanded.set(id,Math.max(0,(expanded.get(id)||0)-1));}
    else if(button.dataset.offerNext){const id=button.dataset.offerNext;expanded.set(id,(expanded.get(id)||0)+1);}
    else return;
    pause();info.hide();paint();
  });
  host.addEventListener('toggle',event=>{const key=event.target.dataset.reason;if(key)event.target.open?reasonOpen.add(key):reasonOpen.delete(key);},true);
  search.addEventListener('input',()=>{page=0;pause();follow=!search.value.trim();paint();scrollTo(0);});
  prev.onclick=()=>{page=Math.max(0,page-1);pause();paint();scrollTo(0);};
  next.onclick=()=>{page++;pause();paint();scrollTo(0);};
  pane.addEventListener('wheel',event=>{
    if(!event.deltaY)return;
    if(event.deltaY<0&&pane.scrollTop<=8)resume();else pause();
  },{passive:true});
  pane.addEventListener('scroll',()=>{
    if(expectedScroll!==null&&Math.abs(pane.scrollTop-expectedScroll)<2){expectedScroll=null;return;}
    expectedScroll=null;
    if(pane.scrollTop<=8)resume();else pause();
  },{passive:true});
  pane.addEventListener('keydown',event=>{
    if(event.target.closest('input,textarea,button,[contenteditable=true]'))return;
    if(event.key==='Home'||['ArrowUp','PageUp'].includes(event.key)&&pane.scrollTop<=8)resume();
    else if(['ArrowDown','PageDown','End'].includes(event.key))pause();
  });
  retry.onclick=()=>{error=false;loadRecipes();};
  root.ProgressCells={hideOverlays(){info.hide();},render(data){
    if(run!==data.run_id){run=data.run_id;recipes={};ready=false;loading=false;error=false;page=0;follow=true;
      expanded.clear();reasonOpen.clear();attempted.clear();metadata.clear();search.value='';info.hide();lastAnchor=null;scrollTo(0);}
    snapshot=data;displayNames=TradeCellUI.displayNames(data.cells.flatMap(cell=>cell.trades.map(trade=>trade.name)));paint();loadRecipes();
  }};
})(globalThis);
