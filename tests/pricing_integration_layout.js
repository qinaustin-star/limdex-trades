async page => {
  const assert=(condition,message)=>{if(!condition)throw Error(message);};
  const errors=[],external=[];
  const out='build/ui-checks'; require('fs').mkdirSync(out,{recursive:true});
  page.on('pageerror',e=>errors.push(String(e)));
  await page.route('**/*',route=>{
    if(route.request().url().startsWith('http://127.0.0.1:58321/')) return route.continue();
    external.push(route.request().url());return route.abort();
  });
  for(const width of [1440,768,375]) for(const theme of ['dark','light']){
    const label=`${width}-${theme}`;
    await page.setViewportSize({width,height:1000});
    await page.goto('http://127.0.0.1:58321/');
    await page.evaluate(async theme=>{
      document.documentElement.dataset.theme=theme;state.userId='77';await loadInventory({force:true});renderCards();
    },theme);
    assert(await page.locator('#v1 #comboBasis').count()===0,label+': generation source outside overlay');
    const card=page.locator('.card[data-asset="101"]');
    assert((await card.innerText()).includes('1.25'),label+': USD missing');
    assert((await page.locator('.card[data-asset="202"]').innerText()).includes('2.25'),label+': RAP USD quote hidden');
    assert(!await card.locator('img[src$="usd.svg"]').count(),label+': decorative USD field icon');
    assert(await card.locator('.cbadge.hold svg.iclock').count()===1,label+': original clock absent');
    await page.locator('#displayBasis').click();
    assert((await page.locator('#displayBasis').innerText()).includes('RoUtility Value'),label+': unlabeled display source');
    await card.click();
    await page.locator('#targetModal.open').waitFor();
    await page.locator('#comboBasis').click();await page.locator('#comboBasis').click();
    assert((await page.locator('#comboBasis').innerText()).includes('USD'),label+': source did not rotate');
    assert(await page.locator('#usdExtraOptions.visible').count()===1,label+': USD eligibility options missing');
    await page.locator('#t2').focus();await page.keyboard.type('12.50');
    assert(await page.locator('#t2').inputValue()==='12.50',label+': typed decimal changed');
    await page.locator('#comboBasis').click();await page.locator('#comboBasis').click();await page.locator('#comboBasis').click();
    assert(await page.locator('#t2').inputValue()==='12.50',label+': source draft lost');
    await page.screenshot({path:`${out}/${label}-combo.png`,animations:'disabled'});
    await page.locator('#targetModal button').filter({hasText:'Cancel'}).click();
    await page.evaluate(async()=>{show(2);await loadInventory();await syncQuickSettings();renderInv();});
    const first=page.locator('#invBody input.val:not([readonly]):not([disabled])').first();
    await first.fill('100');await page.locator('#upgradeBasis').click();
    await first.fill('80');await page.locator('#upgradeBasis').click();await first.fill('1.25');
    assert((await page.locator('#overrideHeading').innerText()).includes('USD'),label+': override source unclear');
    assert((await page.locator('#invBody tr').first().locator('td').nth(3).innerText())==='1.25',label+': USD value column uses points');
    await page.screenshot({path:`${out}/${label}-upgrade.png`,animations:'disabled'});
    await page.locator('#upgradeBasis').click();
    assert(await first.inputValue()==='100',label+': provider override crossed source');
    const settings=page.locator('button[onclick="openSettings()"]');
    await settings.click();await page.locator('#settingsOverlay.open').waitFor();
    const categories=await page.evaluate(()=>SettingsLayout.groups(SET_GROUPS).map(([title])=>title));
    assert(JSON.stringify(await page.locator('#settingsBody > details > summary').allTextContents())===JSON.stringify(categories),label+': Settings categories');
    assert(await page.locator('[data-path="pricing.display_value_basis"]').count()===0,label+': duplicate Settings selector');
    await page.locator('#settingsBody > details > summary').first().focus();await page.keyboard.press('Shift+Tab');
    assert(await page.evaluate(()=>document.activeElement?.getAttribute('onclick')==='saveSettings()'),label+': modal focus escaped');
    await page.evaluate(()=>{for(const d of document.querySelectorAll('#settingsBody > details'))d.open=true;});
    const overflow=await page.evaluate(()=>({body:document.documentElement.scrollWidth>innerWidth+1,modal:[...document.querySelectorAll('.modal-back.open .modal')].some(x=>x.scrollWidth>x.clientWidth+2)}));
    assert(!overflow.body&&!overflow.modal,label+': layout overflow '+JSON.stringify(overflow));
    await page.evaluate(()=>{for(const [i,d] of [...document.querySelectorAll('#settingsBody > details')].entries()) d.open=i===0;document.querySelector('#settingsOverlay .modal').scrollTop=0;});
    await page.screenshot({path:`${out}/${label}-settings.png`,animations:'disabled'});
    await page.locator('#settingsOverlay button[onclick="closeSettings()"]').click();
    assert(await settings.evaluate(el=>el===document.activeElement),label+': Settings focus not restored');
  }
  await page.route('**/api/pricing/catalog',route=>route.fulfill({status:503,contentType:'application/json',body:'{"error":"offline"}'}));
  await page.evaluate(async()=>{await loadPricingCatalog();show(1);renderCards();});
  assert((await page.locator('#pricingStatus').innerText()).includes('unavailable'),'catalog failure silent');
  assert(await page.locator('#pricingRetry').isVisible(),'no catalog retry');
  assert(await page.evaluate(()=>Object.keys(state.pricingCatalog).length)===0,'failed fetch retained unmarked stale prices');
  assert(!errors.length,'page errors: '+errors.join('; '));assert(!external.length,'external requests: '+external.join('; '));
  console.log('pricing integration matrix OK: 1440/768/375, dark/light; source rotation, USD typing, provider overrides, Settings categories/focus, failure recovery; no external requests');
}
