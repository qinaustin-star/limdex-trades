/* Review filters data before rendering, so row count stays bounded for large runs. */
(function(root){
  "use strict";
  const search=$("reviewSearch"),scroller=$("reviewScroll");
  if(!search||!scroller)return;
  const metadata=new Map(),attempted=new Set(),missing=new Set();
  let pageSize=12,page=0,entries=[],ids=[],lastRows=null,lastInventory=null,lastCatalog=null,inFlight=false,fitFrame=0;
  function index(rows,inventory,format,usdFormat){
    if(lastRows===rows&&lastInventory===state.inv&&lastCatalog===state.pricingCatalog)return;
    lastRows=rows;lastInventory=state.inv;lastCatalog=state.pricingCatalog;
    const allIds=new Set();
    entries=rows.map((trade,index)=>{
      const payload=trade.payload||{},review=trade.review||{};
      const itemIds=(trade.path==="downgrade"?[payload.anchor_asset_id,...(payload.item_ids||[])]:
        trade.path==="upgrade"?[...(payload.give_ids||[]),payload.get_id]:
        [...Object.keys(payload.offer||{}),...Object.keys(payload.require||{})]).filter(id=>id!=null).map(String);
      itemIds.forEach(id=>allIds.add(id));
      const aliases=reviewSearchAliases(trade,inventory,metadata);
      const comparison=reviewComparison(trade,inventory,format,usdFormat);
      const text=[trade.group_name,trade.path,BASIS_LABELS[trade.generation?.basis],review.base_name,review.get_name,
        ...(review.give_names||[]),...(review.item_names||[]),comparison.give,comparison.get,comparison.value,comparison.rap,
        comparison.overpay,comparison.demand,ItemMarket.averageDemand(comparison.demand),...aliases].filter(value=>value!=null).join(" ").toLocaleLowerCase();
      return {trade,index,text};
    });
    ids=[...allIds];
  }
  function matches(){
    const terms=search.value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
    return terms.length?entries.filter(row=>terms.every(term=>row.text.includes(term))):entries;
  }
  function window(rows,inventory,format,usdFormat){
    index(rows,inventory,format,usdFormat);
    const filtered=matches(),pages=Math.max(1,Math.ceil(filtered.length/pageSize));
    page=Math.min(page,pages-1);
    const offset=page*pageSize,visible=filtered.slice(offset,offset+pageSize),query=search.value.trim();
    $("reviewCount").textContent=query?`${filtered.length.toLocaleString()} / ${rows.length.toLocaleString()}`:rows.length.toLocaleString();
    $("reviewCount").setAttribute('aria-label',query?`${filtered.length.toLocaleString()} matching trades out of ${rows.length.toLocaleString()}`:`${rows.length.toLocaleString()} trades`);
    $("reviewPageStatus").textContent=`Page ${page+1} of ${pages}`;
    $("reviewPrev").disabled=page===0;$("reviewNext").disabled=page>=pages-1;
    const pending=inFlight||ids.some(id=>!attempted.has(id)),incomplete=ids.some(id=>missing.has(id));
    $("reviewSearchStatus").hidden=!query||(!pending&&!incomplete);
    $("reviewSearchStatus").textContent=pending?"Loading item names…":"Some item names unavailable";
    // Defer requests until the current render has finished.
    queueMicrotask(hydrate);
    return visible;
  }
  function fit(){
    cancelAnimationFrame(fitFrame);
    fitFrame=requestAnimationFrame(()=>{
      if(!$("v3").classList.contains('active')||!scroller.clientHeight)return;
      const host=$("reviewList"),cells=[...host.querySelectorAll('.review-cell')];
      if(!cells.length)return;
      const padding=getComputedStyle(scroller),
        available=scroller.clientHeight-parseFloat(padding.paddingTop)-parseFloat(padding.paddingBottom);
      const grid=getComputedStyle(host),columns=grid.gridTemplateColumns.split(/\s+/).length,gap=parseFloat(grid.rowGap)||0,
        height=Math.max(...cells.map(cell=>cell.getBoundingClientRect().height)),
        rowLimit=innerWidth>=900?4:100,
        capacity=Math.min(100,columns*Math.min(rowLimit,Math.max(1,Math.floor((available+gap)/(height+gap)))));
      if(capacity===pageSize)return;
      const focused=document.activeElement?.closest('[data-review-index]'),filtered=matches(),
        anchor=focused?filtered.findIndex(row=>row.index===Number(focused.dataset.reviewIndex)):page*pageSize;
      page=Math.floor(Math.max(0,anchor)/capacity);pageSize=capacity;scroller.scrollTop=0;
      renderReview();
    });
  }
  async function hydrate(){
    if(inFlight)return;
    const batch=ids.filter(id=>!attempted.has(id)).slice(0,100);
    if(!batch.length)return;
    batch.forEach(id=>attempted.add(id));inFlight=true;
    try{
      const response=await fetch('/api/catalog/lookup',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({ids:batch,include_images:false})});
      if(!response.ok)throw new Error('lookup failed');
      const data=await response.json(),found=new Set();
      for(const item of data.rows||[]){const id=String(item.id);metadata.set(id,{...metadata.get(id),...item,image_url:item.image_url||metadata.get(id)?.image_url});found.add(id);missing.delete(id);}
      for(const id of batch)if(!found.has(id))missing.add(id);
    }catch{batch.forEach(id=>missing.add(id));}
    finally{
      inFlight=false;lastRows=null;
      // Data can arrive while a name field is being edited. Avoid rebuilding that field mid-keystroke.
      if(!$("reviewList").contains(document.activeElement))renderReview();
      else queueMicrotask(hydrate);
    }
  }
  function filter(){
    page=0;scroller.scrollTop=0;lastRows=null;
    // Retry failed metadata when the user searches again.
    for(const id of missing)attempted.delete(id);
    missing.clear();
    renderReview();
  }
  function turn(delta){page=Math.max(0,page+delta);scroller.scrollTop=0;renderReview();}
  function reveal(trade){
    const filtered=matches(),index=filtered.findIndex(row=>row.trade===trade);
    if(index<0){search.focus();return;}
    page=Math.floor(index/pageSize);renderReview();
    const row=$("reviewList").querySelector(`[data-review-index="${state.results.indexOf(trade)}"]`);
    row?.querySelector('[data-review-actions]')?.focus();
  }
  $("reviewPrev").onclick=()=>turn(-1);$("reviewNext").onclick=()=>turn(1);
  $("reviewList").addEventListener('focusout',()=>{
    if(lastRows===null)queueMicrotask(()=>{if(!$("reviewList").contains(document.activeElement))renderReview();});
  });
  const observer=new ResizeObserver(fit);observer.observe(scroller);observer.observe($("reviewList"));
  root.ReviewList={window,filter,reveal,fit,item:id=>metadata.get(String(id)),
    mergeItems(items){for(const item of items){const id=String(item.id);metadata.set(id,{...metadata.get(id),...item,image_url:item.image_url||metadata.get(id)?.image_url});}lastRows=null;}};
})(globalThis);
