/* Prepared users and compact name cells for their matching trades. */
(function(root){
  'use strict';
  const host=$('usersView'),pane=$('recipientsPane');if(!host||!pane)return;
  host.classList.add('match-grid');
  const toolbar=document.createElement('div');toolbar.className='match-toolbar';toolbar.hidden=true;
  toolbar.innerHTML='<input type="search" name="user-search" maxlength="200" autocomplete="off" placeholder="Search users, trades or items" aria-label="Search all prepared users, trade names, and items">'+
    '<span class="queued-count" data-user-count role="status" aria-live="polite"></span>'+
    '<span class="match-progress" hidden></span>'+
    '<nav class="queue-paging" aria-label="User pages"><span class="sr-only" data-match-range role="status" aria-live="polite"></span><button type="button" data-match-prev aria-label="Previous users">&#8249;</button><button type="button" data-match-next aria-label="Next users">&#8250;</button></nav>';
  host.before(toolbar);
  const search=toolbar.querySelector('input'),count=toolbar.querySelector('[data-user-count]'),range=toolbar.querySelector('[data-match-range]'),prev=toolbar.querySelector('[data-match-prev]'),next=toolbar.querySelector('[data-match-next]');
  let key=null,start=0,pageSize=12,rows=[],fitFrame=0,measuredWidth=0;
  let provisional=false;
  const activity=toolbar.querySelector('.match-progress');
  function progress(snapshot){
    const stage=snapshot?.preparation||{};
    const label=stage.stage==='owners'?'Owners':stage.stage==='profiles'?(snapshot.summary||'Checking'):'Matching';
    const counts=stage.total&&stage.stage!=='profiles'?' '+stage.completed+'/'+stage.total:'';
    activity.textContent=snapshot?.cached?'Cached':snapshot?.preparing?label+counts:'';
    activity.hidden=!activity.textContent;
  }
  const previousPages=[],heights=new Map(),avatars=new Map(),avatarAttempts=new Set();let avatarFlight=false;
  function matches(){
    const terms=search.value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
    return terms.length?rows.filter(row=>terms.every(term=>row.text.includes(term))):rows;
  }
  function fit(){
    cancelAnimationFrame(fitFrame);
    fitFrame=requestAnimationFrame(()=>{
      if(measure(matches()))paint();
    });
  }
  function measure(filtered){
    if(pane.hidden||!pane.clientHeight)return;
    const cells=[...host.querySelectorAll('.match-recipient')];if(!cells.length)return;
    const grid=getComputedStyle(host),padding=getComputedStyle(pane),bar=getComputedStyle(toolbar),
      columns=grid.gridTemplateColumns.split(/\s+/).length,gap=parseFloat(grid.rowGap)||0,
      width=cells[0].getBoundingClientRect().width,
      available=pane.clientHeight-parseFloat(padding.paddingTop)-parseFloat(padding.paddingBottom)-toolbar.offsetHeight-(parseFloat(bar.marginBottom)||0);
    if(Math.abs(width-measuredWidth)>.5){heights.clear();measuredWidth=width;}
    for(const cell of cells)heights.set(cell.dataset.matchId,cell.getBoundingClientRect().height);
    // Remember measured rows so a tall name list just beyond the page edge
    // cannot make the page repeatedly grow and shrink as it enters/leaves.
    const fallback=Math.min(...cells.map(cell=>cell.getBoundingClientRect().height));
    let capacity=0,used=0;
    for(let index=start;index<filtered.length&&capacity+columns<=100;index+=columns){
      const group=filtered.slice(index,index+columns),height=Math.max(...group.map(({user,index})=>heights.get(String(user.user_id??index))||fallback));
      if(capacity&&used+gap+height>available)break;
      used+=(capacity?gap:0)+height;capacity+=group.length;
    }
    capacity=Math.max(1,capacity);
    if(capacity===pageSize)return;
    pageSize=capacity;
    pane.scrollTop=0;
    return true;
  }
  async function hydrateAvatars(users){
    if(provisional||avatarFlight)return;
    const missing=users.filter(({user})=>!user.avatar&&!avatars.has(String(user.user_id))&&!avatarAttempts.has(String(user.user_id))).slice(0,12).map(({user})=>String(user.user_id));
    if(!missing.length)return;
    const run=key;missing.forEach(id=>avatarAttempts.add(id));avatarFlight=true;
    try{
      const response=await fetch('/api/users/avatars?ids='+encodeURIComponent(missing.join(',')));
      if(response.ok&&key===run){const data=await response.json();for(const [id,url] of Object.entries(data.avatars||{}))avatars.set(id,url);paint();}
    }catch{ /* User names remain usable without avatars. */ }
    finally{avatarFlight=false;}
  }
  function paint(){
    const filtered=matches();start=Math.min(start,Math.max(0,filtered.length-1));
    setSendStatus('','');
    // Estimate with the current page, then measure any newly exposed rows
    // before a frame can present an incorrect page boundary. A tall last row
    // can shrink the estimate. Defer further reflow to the resize observer.
    let visible=renderPage(filtered);
    for(let pass=0;pass<2 && measure(filtered);pass++)visible=renderPage(filtered);
    queueMicrotask(()=>hydrateAvatars(visible));
  }
  function renderPage(filtered){
    const visible=filtered.slice(start,start+pageSize);
    count.textContent=search.value.trim()?`${filtered.length.toLocaleString()} / ${rows.length.toLocaleString()}`:rows.length.toLocaleString();
    count.setAttribute('aria-label',search.value.trim()?`${filtered.length.toLocaleString()} matching users out of ${rows.length.toLocaleString()}`:`${rows.length.toLocaleString()} users`);
    range.textContent=filtered.length?`${start+1}\u2013${start+visible.length} of ${filtered.length.toLocaleString()}`:'0 users';
    prev.disabled=start===0;next.disabled=start+pageSize>=filtered.length;toolbar.hidden=!rows.length;
    StableDOM.render(host,visible.map(({user,index,tradeNames})=>{
      const id=String(user.user_id??index),avatar=user.avatar||avatars.get(id),count=(user.trades||[]).length;
      return `<section class="progress-recipient match-recipient" data-match-id="${esc(id)}" data-render-key="matched-user-${esc(id)}" aria-label="User ${index+1}: ${esc(user.username)}">
        <div class="progress-person"><span class="loop-position">${provisional?'…':'#'+esc(user.rank||index+1)}</span><div class="progress-avatar">${avatar?`<img src="${esc(img(avatar))}" alt="" width="30" height="30">`:''}</div><div class="progress-person-name"><b title="${esc(user.username)}">${esc(user.username)}</b><span>Oldest item ${Number.isFinite(Number(user.oldest_days))?Number(user.oldest_days).toFixed(1):'\u2014'} days</span></div><span class="progress-counts">${count} ${count===1?'match':'matches'}</span></div>
        ${tradeNames.length?`<div class="user-trade-names" role="list" aria-label="Matched trades for ${esc(user.username)}">${tradeNames.map(({base,suffix},i)=>`<span class="user-trade-name" role="listitem" data-render-key="user-trade-name-${i}" title="${esc(base+suffix)}"><span class="trade-name-text">${esc(base)}</span>${suffix?`<span class="trade-name-source">${esc(suffix)}</span>`:''}</span>`).join('')}</div>`:''}</section>`;
    }).join('')||`<div class="progress-empty">${search.value.trim()?'No matching users':'No users found'}</div>`);
    return visible;
  }
  search.addEventListener('input',()=>{start=0;previousPages.length=0;pane.scrollTop=0;paint();});
  prev.onclick=()=>{start=previousPages.pop()??0;pane.scrollTop=0;paint();};
  next.onclick=()=>{previousPages.push(start);start+=pageSize;pane.scrollTop=0;paint();};
  // A breakpoint can move the Send toolbar before the resize observer runs.
  // Refit in that frame too, after the media query change has been delivered.
  root.addEventListener('resize',fit);
  const observer=new ResizeObserver(fit);observer.observe(pane);observer.observe(host);observer.observe(toolbar);
  root.MatchCards={progress,hideOverlays(){},hide(){
    cancelAnimationFrame(fitFrame);toolbar.hidden=true;rows=[];key=null;
  },render(data,runKey){
    provisional=!!data.partial;
    progress(data.cached?data:lastSendSnapshot);
    if(key!==runKey){key=runKey;start=0;previousPages.length=0;avatars.clear();avatarAttempts.clear();search.value='';}
    heights.clear();
    if(data.item_badges)state.itemBadgeMap={...state.itemBadgeMap,...data.item_badges};
    const prepared=(data.preview||[]).map(person=>({...person,trades:person.trades||(person.trade_types||[]).map(name=>data.trades_by_name?.[name]).filter(Boolean)})),
      displayNames=TradeCellUI.displayNames(prepared.flatMap(user=>user.trades.map(trade=>trade.type)));
    rows=prepared.map((user,index)=>{
      const words=[user.username,user.display_name,user.user_id];
      for(const trade of user.trades||[]){words.push(trade.type,displayNames.get(trade.type));for(const row of [...trade.offer||[],...trade.required||[]]){words.push(row.id,row.name,row.acronym);}}
      return {user,index,tradeNames:user.trades.map(trade=>TradeCellUI.nameParts(trade.type)),text:words.filter(x=>x!=null).join(' ').toLocaleLowerCase()};
    });paint();
  }};
})(globalThis);
