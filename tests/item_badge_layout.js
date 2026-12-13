async page => {
  const errors = [];
  const external = [];
  const out='build/ui-checks'; require('fs').mkdirSync(out,{recursive:true});
  page.on('pageerror', e => errors.push(String(e)));
  await page.route('**/*', route => {
    const href = route.request().url();
    if(href.startsWith('http://127.0.0.1:58321/')) return route.continue();
    external.push(href);
    return route.abort();
  });
  await page.goto('http://127.0.0.1:58321/');
  await page.evaluate(async () => {
    state.userId=77;
    await loadInventory({force:true});
    renderCards();
  });
  const inspect = async label => {
    const openModals=await page.locator('.modal-back.open').evaluateAll(xs=>xs.map(x=>x.id));
    if(label.includes('-custom')) {
      if(!openModals.includes('customModal')) throw new Error(label+': custom modal not open');
    } else if(openModals.length) throw new Error(label+': unexpected modal '+openModals.join(','));
    const problems = await page.locator('.item-badges:visible').evaluateAll(rails => {
      const bad=[];
      const box = el => el.getBoundingClientRect();
      const intersects = (a,b) => a.left<b.right && a.right>b.left && a.top<b.bottom && a.bottom>b.top;
      for(const rail of rails){
        const r=box(rail), badges=[...rail.querySelectorAll('.item-badge')], rects=badges.map(box);
        if(rail.scrollWidth>rail.clientWidth+1) bad.push('rail overflow');
        const owner=rail.closest('.card,.slot,.invcard,.uitem,td,.trade-row');
        if(owner && owner.scrollWidth>owner.clientWidth+1) bad.push('owner overflow');
        for(let i=0;i<rects.length;i++){
          const a=rects[i];
          if(a.width<23.5 || a.height<23.5) bad.push('badge shrunk '+a.width+'x'+a.height+' '+(rail.closest('.slot,.invcard,.card,.uitem,td,.trade-row')?.className||''));
          if(a.left<r.left-1 || a.right>r.right+1 || a.top<r.top-1 || a.bottom>r.bottom+1) bad.push('clipped');
          for(let j=i+1;j<rects.length;j++){
            const b=rects[j];
            if(intersects(a,b)) bad.push('badge overlap');
            if(Math.abs(a.top-b.top)<1 && Math.max(b.left-a.right,a.left-b.right)<5.5) bad.push('horizontal gap');
            if(Math.abs(a.left-b.left)<1 && Math.max(b.top-a.bottom,a.top-b.bottom)<5.5) bad.push('vertical gap');
          }
          if(owner) for(const control of owner.querySelectorAll('.cimg,.invimg,.slot-art,.copy-status,button,input,.ckmark,.xmark,.slot-remove')){
            const style=getComputedStyle(control), b=box(control);
            if(style.display!=='none' && Number(style.opacity)!==0 && b.width && b.height && intersects(a,b)) bad.push('art/control overlap');
          }
        }
      }
      return bad;
    });
    if(problems.length) throw new Error(label+': '+problems.join(','));
    if(label.endsWith('-custom')){
      const layout=await page.evaluate(()=>({
        freshBadges:state.itemBadgeMap['101'],
        requestHasProjected:document.querySelector('#cReqSlots [data-badge="projected"]')!==null,
        badgeImages:[...document.querySelectorAll('.slot .item-badge img')].map(x=>[x.getBoundingClientRect().width,x.getBoundingClientRect().height]),
        statusImages:[...document.querySelectorAll('.slot .item-badge-status img')].map(x=>[x.getBoundingClientRect().width,x.getBoundingClientRect().height]),
        empty:[...document.querySelectorAll('.slot.empty')].map(x=>{const a=x.getBoundingClientRect(),b=x.querySelector('.slot-art')?.getBoundingClientRect();return b?[a.width,a.height,b.width,b.height]:[a.width,a.height,0,0]}),
        requestHold:document.querySelectorAll('#cReqSlots .item-badge-status').length,
        hiddenHolds:[...document.querySelectorAll('.cimg .cbadge.hold img')].filter(x=>getComputedStyle(x).display==='none').length
      }));
      if(!layout.freshBadges?.includes('projected')||!layout.requestHasProjected) throw new Error(label+': old empty snapshot hid fresh search warning');
      if(layout.badgeImages.some(([w,h])=>Math.abs(w-18)>.5||Math.abs(h-18)>.5)) throw new Error(label+': badge artwork size '+JSON.stringify(layout.badgeImages));
      if(layout.statusImages.some(([w,h])=>Math.abs(w-16)>.5||Math.abs(h-16)>.5)) throw new Error(label+': hold status artwork size '+JSON.stringify(layout.statusImages));
      if(layout.empty.some(([w,_h,aw,ah])=>!aw||!ah||Math.abs(aw-ah)>1||aw<w*.85)) throw new Error(label+': empty slot lost square art target '+JSON.stringify(layout.empty));
      if(layout.requestHold) throw new Error(label+': request item inherited local hold state');
      if(layout.hiddenHolds) throw new Error(label+': hold icon hidden by thumbnail image rule');
    }
    await page.screenshot({path:out+'/'+label+'.png',fullPage:true});
  };
  for (const width of [1440, 768, 375]) {
    await page.setViewportSize({width, height:1000});
    for (const theme of ['dark', 'light']) {
      await page.evaluate(t => document.documentElement.dataset.theme=t, theme);
      await page.waitForTimeout(250);
      await page.evaluate(() => {show(1); renderCards();});
      await page.waitForTimeout(250);
      await page.waitForSelector('.item-badges .item-badge');
      const prefix=width+'-'+theme;
      await inspect(prefix+'-downgrade');
      await page.evaluate(() => {show(2); renderInv();});
      await inspect(prefix+'-upgrade');
      await page.evaluate(async () => {
        customFocusSide='request';
        customOffer=['101','101','202','303']; customReq=['101'];
        for(const item of state.inv) customCache[String(item.asset_id)]={...item,id:String(item.asset_id)};
        state.itemBadgeMap={'101':[]};
        $('cSearch').value='fixture';
        $('customModal').classList.add('open'); renderCustomTrade(); await customSearch();
      });
      await page.waitForTimeout(250);
      await inspect(prefix+'-custom');
      if(width===375 && theme==='dark'){
        const before=await page.evaluate(()=>customOffer.filter(Boolean).length);
        await page.locator('#cOfferSlots .slot[role="button"]').first().focus();
        await page.keyboard.press('Enter');
        const after=await page.evaluate(()=>customOffer.filter(Boolean).length);
        if(after!==before-1) throw new Error('Keyboard slot removal did not work');
      }
      await page.evaluate(() => {
        document.querySelectorAll('.modal-back.open').forEach(el=>el.classList.remove('open'));
        state.results=[{path:'custom',group_name:'Fixture',contributionId:'fixture',
          payload:{offer:{101:2},require:{202:1},offer_robux:100,require_robux:0},detail:'Fixture trade'}];
        show(3); renderReview();
      });
      await page.waitForTimeout(250);
      await inspect(prefix+'-review');
      await page.evaluate(async () => {show(4); setSendView('cards'); await loadGate(true,true);});
      await inspect(prefix+'-send');
      await page.evaluate(async () => {setSendView('users'); await loadUsersPreview(true);});
      await inspect(prefix+'-users');
      await page.evaluate(() => {
        const probe=document.createElement('div'); probe.id='badgeWrapProbe'; probe.style.width='78px';
        probe.innerHTML=ItemBadges.render(['projected','hyped','hoarded','ultra-rare']);
        document.body.appendChild(probe);
      });
      await inspect(prefix+'-narrow-probe');
      const rows=await page.locator('#badgeWrapProbe .item-badge').evaluateAll(xs=>new Set(xs.map(x=>Math.round(x.getBoundingClientRect().top))).size);
      if(rows<2) throw new Error('Narrow rail did not wrap');
      await page.locator('#badgeWrapProbe').evaluate(el=>el.remove());
    }
  }
  if(errors.length) throw new Error(errors.join('\n'));
  if(external.length) throw new Error('Unexpected outbound requests: '+external.join(','));
}
