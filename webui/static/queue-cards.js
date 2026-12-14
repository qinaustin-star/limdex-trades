/* Staged recipes stay separate from recipient progress and sending snapshots. */
(function(root){
  "use strict";
  const host = $("queueList"), pane = $("queuePane");
  if(!host || !pane) return;
  const icons = {
    more:'<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="19" cy="12" r="1.4"/></svg>',
    grip:'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5h.01M15 5h.01M9 12h.01M15 12h.01M9 19h.01M15 19h.01"/></svg>',
    edit:'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 5 4 4M4 20l4-1L20 7a2.8 2.8 0 0 0-4-4L4 15z"/></svg>',
    copy:'<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M15 8V4H4v11h4"/></svg>',
    remove:'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg>',
    down:'<svg class="queue-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>',
  };
  const layers = document.createElement("div");
  layers.innerHTML = `<div class="queue-action-menu" id="loopContextMenu" role="menu" aria-label="Queued trade actions" hidden>
    <button type="button" role="menuitem" data-action="edit">${icons.edit}Edit</button>
    <button type="button" role="menuitem" data-action="copy">${icons.copy}Duplicate</button>
    <div class="queue-action-reason" hidden>Stop sending to change the queue.</div>
    <button type="button" role="menuitem" data-action="remove">${icons.remove}Remove</button></div>`;
  document.body.append(layers);
  const menu = $("loopContextMenu");
  const keyIds = new Map(), idKeys = new Map(), itemCache = new Map(), attempted = new Set(), expanded = new Set();
  const metadataAttempted = new Set(), pageSize = 60;
  let query = "", pageIndex = 0, searchEntries = [], indexedRows = null, indexedCatalog = null, indexedInventory = null;
  let metadataIds = [], visibleItemIds = [], pageAfter = null, metadataFlight = false, metadataFailed = false;
  let sequence = 0, writing = false, editor = null, savingEditor = false, menuContext = null, undo = null, signature = "", lookupFlight = false;
  const locked = ()=>writing || sendRunning || sendStarting;
  const recipe = entry=>PricingState.recipeKey(entry);
  const contributions = ()=>state.pricing.queueContributions.length ? state.pricing.queueContributions : state.queue;
  const list = ()=>state.queue || [];
  function keyId(key){
    if(!keyIds.has(key)){const id=String(++sequence);keyIds.set(key,id);idKeys.set(id,key);}
    return keyIds.get(key);
  }
  function entryFor(id){const key=idKeys.get(id);return list().find(entry=>recipe(entry)===key);}
  function sides(entry){const [offer,offRobux,request,reqRobux]=JSON.parse(recipe(entry));return {offer,offRobux,request,reqRobux};}
  function countsObject(pairs){return Object.fromEntries(pairs);}
  function item(id, entry){
    id=String(id);
    const owned=state.inv.find(row=>String(row.asset_id)===id),cached=itemCache.get(id),details=entry?.reviewItems?.[id];
    const value={...state.pricingCatalog?.[id],...cached,...owned,...details,id,asset_id:id};
    value.name=details?.name||owned?.name||cached?.name||state.pricingCatalog?.[id]?.name||"Item "+id;
    value.image_url=owned?.image_url||cached?.image_url||details?.image_url||state.pricingCatalog?.[id]?.image_url||"";
    itemCache.set(id,value);
    return value;
  }
  function origin(entry){
    const type={upgrade:"Upgrade",downgrade:"Downgrade",custom:"Custom"}[entry.path]||"Custom";
    const basis=entry.generation?.basis,src={rolimons_value:"rolimons.svg",routility_value:"routility.png",routility_usd:"usd.svg"}[basis];
    return `<span class="queue-origin"><span class="queue-type">${type}</span>${src?`<img src="/static/${src}" alt="${esc(BASIS_LABELS[basis])}">`:""}</span>`;
  }
  function indexRows(rows,force){
    if(!force&&indexedRows===rows&&indexedCatalog===state.pricingCatalog&&indexedInventory===state.inv)return;
    indexedRows=rows;indexedCatalog=state.pricingCatalog;indexedInventory=state.inv;
    const inventory=reviewInventoryIndex(),ids=new Set();
    searchEntries=rows.map((entry,index)=>{
      const key=recipe(entry),s=sides(entry),itemIds=[...s.offer,...s.request].map(([id])=>String(id));
      const aliases=itemIds.flatMap(id=>{
        ids.add(id);
        const sources=[inventory.get(id),customCache[id],entry.reviewItems?.[id],itemCache.get(id)];
        const source=state.pricingCatalog?.[id],bundle=sources.some(row=>row?.is_bundle);
        const bundleAlias=bundle&&String(source?.id)===id&&String(source?.bundleId)===id;
        return [id,...sources.flatMap(row=>[row?.name,row?.acronym,...(row?.search_aliases||[])]),
          ...(!bundle||bundleAlias?[source?.name,source?.acr]:[])];
      });
      const review=entry.review||{};
      const text=[entry.group_name,entry.path,BASIS_LABELS[entry.generation?.basis],
        review.base_name,review.get_name,...(review.give_names||[]),...(review.item_names||[]),...aliases]
        .filter(value=>value!=null).join(" ").toLocaleLowerCase();
      return {entry,index,key,itemIds,text};
    });
    metadataIds=[...ids];
  }
  function render(force=false){
    if(drag.deferRender(()=>render(true))) return;
    const disabled=locked(),rows=list();
    indexRows(rows,force);
    const terms=query.split(/\s+/).filter(Boolean),matches=terms.length?searchEntries.filter(row=>terms.every(term=>row.text.includes(term))):searchEntries;
    const pages=Math.max(1,Math.ceil(matches.length/pageSize));
    pageIndex=Math.min(pageIndex,pages-1);
    const offset=pageIndex*pageSize,visible=matches.slice(offset,offset+pageSize);
    pageAfter=matches[offset+pageSize]?.key??null;
    visibleItemIds=[...new Set(visible.flatMap(row=>row.itemIds))];
    $("queuedCount").textContent=query?`${matches.length.toLocaleString()} / ${rows.length.toLocaleString()}`:rows.length.toLocaleString();
    $("queueRange").textContent=matches.length?`${offset+1}\u2013${offset+visible.length} of ${matches.length.toLocaleString()}`:"0 results";
    $("queuePrev").disabled=pageIndex===0;$("queueNext").disabled=pageIndex>=pages-1;
    const pending=metadataFlight||metadataIds.some(id=>!metadataAttempted.has(id));
    $("queueSearchStatus").hidden=!query||(!pending&&!metadataFailed);
    $("queueSearchStatus").textContent=pending?"Loading item names...":"Some item names unavailable";
    $("queuedLock").hidden=!(sendRunning||sendStarting);
    host.classList.toggle("queue-locked",disabled);
    host.classList.toggle("queue-filtered",Boolean(query));
    host.setAttribute("aria-busy",String(writing));
    host.hidden=false;
    if(editor&&!savingEditor){
      $("cSubmit").disabled=sendRunning||sendStarting;
      if(sendRunning||sendStarting)$("cError").textContent="Stop sending before saving changes to the queue.";
    }
    if(menuContext && (!entryFor(menuContext.id)||sendView!=="queue")) closeMenu();
    if(menuContext){menu.querySelectorAll("button").forEach(button=>button.disabled=disabled);menu.querySelector('.queue-action-reason').hidden=!disabled;}
    const next=JSON.stringify([visible.map(row=>[row.entry,row.index]),disabled,query,pageIndex,state.itemBadgeMap]);
    if(!force && signature===next){info.refresh();hydrateMetadata();return;}
    signature=next;
    const inventory=reviewInventoryIndex();
    StableDOM.render(host,visible.map(({entry,index})=>{
      const key=recipe(entry),id=keyId(key),s=sides(entry),name=entry.group_name||"Trade "+(index+1),c=reviewComparison(entry,inventory);
      const facts=entry.review?[["Value",c.value],["RAP",c.rap],["Overpay",c.overpay],["Demand",c.demand]]:
        [["Offer items",s.offer.reduce((total,[,count])=>total+Number(count),0)],["Request items",s.request.reduce((total,[,count])=>total+Number(count),0)],
         ["Offered Robux",Number(s.offRobux).toLocaleString()],["Requested Robux",Number(s.reqRobux).toLocaleString()]];
      return `<article class="loop-row" data-trade-key="${id}" data-render-key="recipe-${id}" role="listitem" tabindex="0" aria-label="Queued trade ${index+1}" aria-posinset="${index+1}" aria-setsize="${rows.length}" aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown Control+d Shift+F10">
        <div class="loop-card-top"><div class="loop-heading"><span class="loop-grip" aria-hidden="true">${icons.grip}</span><b class="loop-position">${index+1}</b><span class="queue-name" title="${esc(name)}">${esc(name)}</span></div>
        <button class="queue-menu-trigger" type="button" aria-label="Actions for queued trade ${index+1}" aria-haspopup="menu" aria-expanded="${menuContext?.id===id}" data-menu-trigger>${icons.more}</button></div>
        ${TradeCellUI.preview(entry,id=>item(id,entry))}
        <details class="queue-details" data-recipe="${id}" ${expanded.has(key)?"open":""}><summary aria-label="Details for queued trade ${index+1}">${origin(entry)}${icons.down}</summary>
        <dl>${facts.map(([label,value])=>`<dt>${esc(label)}</dt><dd>${esc(value)}</dd>`).join("")}</dl></details></article>`;
    }).join("")||emptyState(query?"No matching trades":"No trades queued",query?"":"Generate or add trades in Review, then choose Next."));
    info.refresh();
    hydrate();
    hydrateMetadata();
  }
  async function hydrateMetadata(){
    if(metadataFlight)return;
    const ids=metadataIds.filter(id=>!metadataAttempted.has(id)).slice(0,100);
    if(!ids.length)return;
    ids.forEach(id=>metadataAttempted.add(id));metadataFlight=true;
    try{
      const response=await fetch('/api/catalog/lookup',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids,include_images:false})});
      if(!response.ok)throw new Error('lookup failed');
      const data=await response.json();
      const found=new Set();
      for(const row of data.rows||[]){const id=String(row.id),previous=itemCache.get(id);found.add(id);itemCache.set(id,{...previous,...row,image_url:row.image_url||previous?.image_url});}
      if(ids.some(id=>!found.has(id)&&!itemCache.get(id)?.acronym&&!state.pricingCatalog?.[id]?.acr))metadataFailed=true;
    }catch{metadataFailed=true;}
    finally{metadataFlight=false;render(true);}
  }
  async function hydrate(){
    if(lookupFlight)return;
    const ids=visibleItemIds.filter(id=>!itemCache.get(id)?.image_url&&!attempted.has(id)).slice(0,100);
    if(!ids.length)return;
    ids.forEach(id=>attempted.add(id));lookupFlight=true;
    try{
      const response=await fetch('/api/catalog/lookup',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids})});
      if(!response.ok)return;
      const data=await response.json();
      for(const row of data.rows||[]){const id=String(row.id);itemCache.set(id,{...itemCache.get(id),...row});}
      if(data.item_badges)state.itemBadgeMap={...state.itemBadgeMap,...data.item_badges};
      render(true);
    }catch{ /* The named placeholders stay usable if thumbnails are unavailable. */ }
    finally{lookupFlight=false;hydrate();}
  }
  function focus(key){
    const terms=query.split(/\s+/).filter(Boolean),matches=terms.length?searchEntries.filter(row=>terms.every(term=>row.text.includes(term))):searchEntries;
    const index=matches.findIndex(row=>row.key===key);
    if(index>=0&&Math.floor(index/pageSize)!==pageIndex){pageIndex=Math.floor(index/pageSize);pane.scrollTop=0;render(true);}
    host.querySelector(`[data-trade-key="${keyId(key)}"]`)?.focus({preventScroll:true});
  }
  function notice(text,restore=null){
    undo=restore;$("queueNotice").hidden=false;$("queueNoticeText").textContent=text;$("queueUndo").hidden=!restore;
  }
  async function write(candidate,revision=state.queueRevision){
    if(locked()){toast("Stop sending before changing the queue.");return false;}
    writing=true;render();
    try{
      const response=await fetch('/api/queue',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({contributions:candidate,revision})});
      const data=await response.json();
      if(!response.ok){
        if(response.status===409)await refreshQueue();
        throw new Error(response.status===409?"The queue changed. Review the latest queue and try again.":data.error||"Could not save the queue.");
      }
      state.queueRevision=data.revision;state.queue=data.queue;state.pricing.queueContributions=data.contributions;
      scheduleCachedUsers();
      return true;
    }catch(error){toast(String(error.message||error));return false;}
    finally{writing=false;render(true);}
  }
  function ordered(keys,all=contributions()){
    const groups=new Map();
    for(const entry of all){const key=recipe(entry);if(!groups.has(key))groups.set(key,[]);groups.get(key).push(entry);}
    return keys.flatMap(key=>groups.get(key)||[]);
  }
  async function drop(id,beforeId,copy){
    const source=entryFor(id);if(!source||locked())return;
    if(copy){openEditor(source,true,beforeId==null?null:idKeys.get(beforeId));return;}
    const key=recipe(source),before=beforeId==null?null:idKeys.get(beforeId),keys=list().map(recipe),previous=keys.join("|");
    if(before===key)return;
    keys.splice(keys.indexOf(key),1);
    const index=before==null?keys.length:keys.indexOf(before);if(index<0)return;
    keys.splice(index,0,key);if(keys.join("|")===previous)return;
    if(await write(ordered(keys))){$("queueOrderStatus").textContent=`Trade moved to position ${index+1}.`;focus(key);}
  }
  async function remove(id){
    const entry=entryFor(id);if(!entry||locked())return;
    const key=recipe(entry),all=contributions().slice(),removed=all.filter(row=>recipe(row)===key),next=list()[list().indexOf(entry)+1];
    if(!await write(all.filter(row=>recipe(row)!==key)))return;
    const revision=state.queueRevision;
    notice("Trade removed",async()=>{
      if(state.queueRevision!==revision){notice("The queue changed. Undo is no longer available.");return;}
      const current=contributions().slice(),anchor=next?current.findIndex(row=>recipe(row)===recipe(next)):-1;
      current.splice(anchor<0?current.length:anchor,0,...removed);
      if(await write(current)){notice("Trade restored");focus(key);}
    });
  }
  function closeMenu(restore=false){
    const context=menuContext;menuContext=null;menu.hidden=true;
    context?.trigger?.setAttribute("aria-expanded","false");
    if(restore&&context?.returnFocus?.isConnected)context.returnFocus.focus({preventScroll:true});
  }
  function openMenu(row,x,y,trigger=null){
    const id=row.dataset.tradeKey;if(!entryFor(id))return;
    info.hide();drag.cancel();closeMenu();
    const button=row.querySelector('[data-menu-trigger]');
    menuContext={id,trigger:button,returnFocus:trigger||row};button.setAttribute("aria-expanded","true");
    menu.querySelectorAll("button").forEach(el=>el.disabled=locked());
    menu.querySelector('.queue-action-reason').hidden=!locked();menu.hidden=false;
    const rect=menu.getBoundingClientRect();
    menu.style.left=Math.max(8,Math.min(trigger?x-rect.width:x,innerWidth-rect.width-8))+"px";
    menu.style.top=Math.max(8,Math.min(y,innerHeight-rect.height-8))+"px";
    const first=menu.querySelector('button:not(:disabled)');
    if(first)first.focus({preventScroll:true});else {menu.tabIndex=-1;menu.focus({preventScroll:true});}
  }
  function openEditor(entry,copy=false,before){
    if(locked())return;
    info.hide();closeMenu();
    const key=recipe(entry),s=sides(entry),revision=state.queueRevision;
    const editable=entry.payload?entry:{...entry,path:"custom",payload:{offer:countsObject(s.offer),require:countsObject(s.request),offer_robux:s.offRobux,require_robux:s.reqRobux}};
    addCustomTrade(editable);
    $("customModal").setAttribute("data-queue-edit", "true");
    editor={key,revision,copy,before:before===undefined?(list()[list().indexOf(entry)+1]?recipe(list()[list().indexOf(entry)+1]):null):before};
    $("cSubmit").textContent=copy?"Add copy":"Save changes";
    if(copy)$("cName").value=(entry.group_name||"Trade")+" copy";
  }
  async function saveEditor(custom){
    const context=editor;if(!context)return;
    if(locked()){$("cError").textContent="Stop sending before saving changes to the queue.";return;}
    if(context.revision!==state.queueRevision){$("cError").textContent="The queue changed. Close this editor and reopen the latest trade.";return;}
    const newKey=recipe(custom),all=contributions().slice(),old=all.filter(entry=>recipe(entry)===context.key);
    if(!old.length){$("cError").textContent="This trade is no longer queued.";return;}
    if(all.some(entry=>recipe(entry)===newKey&&(context.copy||recipe(entry)!==context.key))){
      $("cError").textContent="That recipe is already queued. Change an item or a Robux amount to add a separate trade.";return;
    }
    custom.contributionId=context.copy?`queue-copy-${Date.now()}-${++sequence}`:(old[0].contributionId||`queue-edit-${++sequence}`);
    const candidate=context.copy?all:all.filter(entry=>recipe(entry)!==context.key);
    let index=context.copy?(context.before?candidate.findIndex(entry=>recipe(entry)===context.before):candidate.length):all.findIndex(entry=>recipe(entry)===context.key);
    if(index<0)index=candidate.length;
    candidate.splice(index,0,custom);
    savingEditor=true;$("cSubmit").disabled=true;$("cSubmit").textContent="Saving…";
    const saved=await write(candidate,context.revision);
    savingEditor=false;$("cSubmit").disabled=false;
    if(saved){closeCustomTrade();notice(context.copy?"Trade copy added":"Trade updated");focus(newKey);}
    else {$("cError").textContent="Could not save this change. Check the latest queue before retrying.";$("cSubmit").textContent=context.copy?"Add copy":"Save changes";}
  }
  const info=TradeCellUI.attachInfo(host,"queueItemInfo",id=>item(id),{sourceButtonId:"queueItemSource",nameId:"queueItemName"});
  const drag=TradeLoopDrag.attach(host,{scroller:pane,scrollInsetTop:48,scope:()=>`${state.queueRevision}:${pageIndex}:${query}`,disabled:()=>locked()||Boolean(query),
    onDrop:(id,before,copy)=>drop(id,before??(pageAfter?keyId(pageAfter):null),copy),
    onKey(id,event){
      if(locked())return;
      const entry=entryFor(id);if(!entry)return;
      const index=list().indexOf(entry);
      if(event.altKey&&['ArrowUp','ArrowDown'].includes(event.key)){
        if(query){event.preventDefault();toast("Clear search to reorder trades.");return;}
        event.preventDefault();const target=index+(event.key==='ArrowUp'?-1:1);if(target<0||target>=list().length)return;
        const before=event.key==='ArrowUp'?list()[target]:list()[target+1];drop(id,before?keyId(recipe(before)):null,false);
      }else if(event.ctrlKey&&event.key.toLowerCase()==='d'){event.preventDefault();openEditor(entry,true);}
    }});
  host.addEventListener('contextmenu',event=>{const row=event.target.closest('.loop-row');if(row){event.preventDefault();openMenu(row,event.clientX,event.clientY);}});
  host.addEventListener('keydown',event=>{
    if(event.key==='ContextMenu'||event.shiftKey&&event.key==='F10'){
      const row=event.target.closest('.loop-row');if(!row)return;event.preventDefault();const rect=row.getBoundingClientRect();openMenu(row,rect.left+24,rect.top+24);
    }
  });
  host.addEventListener('click',event=>{
    const trigger=event.target.closest('[data-menu-trigger]');if(!trigger)return;
    const row=trigger.closest('.loop-row');if(menuContext?.id===row.dataset.tradeKey){closeMenu(true);return;}
    const rect=trigger.getBoundingClientRect();openMenu(row,rect.right,rect.bottom+4,trigger);
  });
  host.addEventListener('toggle',event=>{
    const node=event.target;if(!node.matches('.queue-details'))return;
    const key=idKeys.get(node.dataset.recipe);if(node.open)expanded.add(key);else expanded.delete(key);
  },true);
  menu.addEventListener('click',event=>{
    const button=event.target.closest('button'),context=menuContext;if(!button||button.disabled||!context)return;
    const entry=entryFor(context.id);closeMenu(true);if(!entry)return;
    if(button.dataset.action==='edit')openEditor(entry);
    else if(button.dataset.action==='copy')openEditor(entry,true);
    else remove(context.id);
  });
  menu.addEventListener('keydown',event=>{
    if(event.key==='Escape'){event.preventDefault();event.stopPropagation();closeMenu(true);return;}
    if(event.key==='Tab'){closeMenu(true);return;}
    const buttons=[...menu.querySelectorAll('button:not(:disabled)')];if(!buttons.length)return;
    if(['ArrowDown','ArrowUp','Home','End'].includes(event.key)){
      event.preventDefault();let next=buttons.indexOf(document.activeElement)+(event.key==='ArrowDown'?1:-1);
      if(event.key==='Home')next=0;if(event.key==='End')next=buttons.length-1;
      buttons[(next+buttons.length)%buttons.length].focus();
    }
  });
  document.addEventListener('pointerdown',event=>{if(!menu.contains(event.target)&&!event.target.closest('[data-menu-trigger]'))closeMenu();});
  pane.addEventListener('wheel',()=>closeMenu(),{passive:true});window.addEventListener('resize',()=>closeMenu());window.addEventListener('blur',()=>closeMenu());
  $("queueSearch").addEventListener('input',()=>{
    query=$("queueSearch").value.trim().toLocaleLowerCase();pageIndex=0;pane.scrollTop=0;info.hide();closeMenu();drag.cancel();render();
  });
  function turnPage(delta){
    info.hide();closeMenu();drag.cancel();pageIndex=Math.max(0,pageIndex+delta);pane.scrollTop=0;render();
  }
  $("queuePrev").onclick=()=>turnPage(-1);$("queueNext").onclick=()=>turnPage(1);
  $("queueUndo").onclick=()=>{const action=undo;if(action&&!locked()){undo=null;$("queueUndo").hidden=true;action();}};
  $("customModal").addEventListener('keydown',event=>{
    if(!$("customModal").classList.contains("open")||event.key!=="Tab")return;
    const fields=[...$("customModal").querySelectorAll('button,input,select,textarea,[tabindex="0"]')].filter(el=>!el.disabled&&el.getClientRects().length);
    const first=fields[0],last=fields[fields.length-1];if(!first)return;
    if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus();}
    else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus();}
  });
  root.TradeQueue={render,saveEditor,closeEditor(){editor=null;$("customModal").removeAttribute("data-queue-edit");},
    hideOverlays(){info.hide();closeMenu();drag.cancel();},get editor(){return editor;},get busy(){return writing;},get savingEditor(){return savingEditor;}};
  render();
})(globalThis);
