/* Real preparation stages and counters from the running worker. */
(function(root){
  'use strict';
  const stages=['setup','owners','matching'];
  const titles={setup:'Loading inventory',exclusions:'Loading recipient exclusions',owners:'Gathering owners',matching:'Matching users',profiles:'Checking recipient filters'};
  function active(data){return ['setup','searching','ready'].includes(data?.phase)&&!data?.cells?.length;}
  function render(host,data={}){
    const progress=data.preparation||{},stage=progress.stage|| (data.phase==='searching'?'owners':'setup');
    const index=Math.max(0,stages.indexOf(stage==='exclusions'?'setup':stage==='profiles'?'matching':stage));
    const total=Number(progress.total)||0,done=Math.min(total,Math.max(0,Number(progress.completed)||0));
    const current=progress.item_name||'',id=String(progress.item_id||''),row=state.pricingCatalog?.[id];
    const detail=(stage==='profiles'||stage==='setup')&&data.summary&&!/^Preparing run[.\u2026]*$/i.test(data.summary)?data.summary:'';
    const art=typeof row?.thumb==='string'?row.thumb:'';
    StableDOM.render(host,`<section class="preparation-card" data-render-key="preparation" aria-label="Preparing users" role="status" aria-live="polite">
      <ol class="preparation-steps">${['Inventory','Owners','Matching'].map((label,i)=>`<li class="${i<index?'complete':i===index?'current':''}" ${i===index?'aria-current="step"':''}><span>${i<index?'&#10003;':i+1}</span>${label}</li>`).join('')}</ol>
      <div class="preparation-heading"><b>${esc(titles[stage]||'Preparing users')}</b>${total?`<span>${done.toLocaleString()} / ${total.toLocaleString()}</span>`:''}</div>
      <div class="preparation-meter ${total?'':'indeterminate'}" role="progressbar" aria-label="${esc(titles[stage]||'Preparing users')}" ${total?`aria-valuemin="0" aria-valuemax="${total}" aria-valuenow="${done}"`:''}><span style="width:${total?done/total*100:35}%"></span></div>
      ${current?`<div class="preparation-item">${art?`<img src="${esc(img(art))}" width="30" height="30" alt="">`:''}<span>${esc(current)}</span></div>`:''}
      ${detail?`<div class="preparation-item"><span>${esc(detail)}</span></div>`:''}
    </section>`);
  }
  root.PreparationUI={active,render};
})(globalThis);
