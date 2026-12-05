/* Shared thumbnail previews and item details for Review and the sending queue. */
(function(root){
  "use strict";
  function sides(entry){
    const [offer,offRobux,request,reqRobux]=JSON.parse(PricingState.recipeKey(entry));
    return {offer,offRobux,request,reqRobux};
  }
  function currency(value){
    if(!value)return "";
    const full=Number(value).toLocaleString(),label=Number(value)>=1e6?
      Number(value).toLocaleString(undefined,{notation:"compact",maximumFractionDigits:2}):full;
    return `<span class="queue-money" title="${esc(full)} Robux"><img src="/static/robux_icon.png" alt="Robux" width="11" height="11">${esc(label)}</span>`;
  }
  function preview(entry,getItem){
    const value=sides(entry);
    function side(pairs,robux,label){
      const ids=pairs.flatMap(([id,n])=>Array(Math.min(Number(n),4)).fill(String(id))).slice(0,4);
      const names=pairs.map(([id,n])=>`${getItem(String(id)).name}${n>1?` x ${n}`:""}`).join(", ");
      const description=label+": "+names+(robux?` + ${Number(robux).toLocaleString()} Robux`:"");
      const tiles=ids.map(id=>{
        const item=getItem(id),name=esc(item.name),art=item.image_url?
          `<img src="${esc(img(item.image_url))}" alt="" width="32" height="32" loading="lazy" decoding="async" onerror="this.classList.add('imgfail')"><span class="queue-placeholder" aria-hidden="true">?</span>`:
          '<span class="queue-placeholder" aria-hidden="true" style="display:grid">?</span>';
        return `<span data-loop-item="${esc(id)}" role="img" tabindex="0" aria-label="${name}">${art}</span>`;
      }).join("");
      return `<div class="queue-side" role="group" aria-label="${esc(description)}"><div class="queue-items">${tiles}</div><div class="queue-money">${currency(robux)}</div></div>`;
    }
    return `<div class="queue-preview">${side(value.offer,value.offRobux,"Give")}<span class="queue-arrow" aria-label="for">&#8594;</span>${side(value.request,value.reqRobux,"Get")}</div>`;
  }
  const badgeNames={projected:["Projected","The RAP looks inflated, so treat it with care."],hyped:["Hyped","Lots of attention right now, so the price can swing."],
    hoarded:["Hoarded","A few owners hold most of the copies, so the price can swing."],rare:["Rare","Very few copies exist."],"ultra-rare":["Ultra Rare","One of the rarest limiteds, very few copies exist."]};
  function itemDetails(data){
    const id=String(data.id??data.asset_id),routility=state.displayValueBasis!=="rolimons_value",price=displayValue(data),names=["Terrible","Low","Normal","High","Amazing"];
    let demand=routility?state.pricingCatalog?.[id]?.demand:data.demand;
    if(typeof demand==='string'&&!/^\d$/.test(demand))demand=names.findIndex(name=>name.toLowerCase()===demand.toLowerCase());
    demand=demand==null||demand===""?-1:Number(demand);
    const flags=new Set(itemBadgesFor(data));
    const badges=Object.keys(badgeNames).filter(key=>flags.has(key)&&(key!=="rare"||!flags.has("ultra-rare"))).map(key=>({key,label:badgeNames[key][0],description:badgeNames[key][1],icon:`/static/item-badges/${key}.png`}));
    return {name:data.name,source:routility?"RoUtility":"Rolimons",icon:routility?"/static/routility.png":"/static/rolimons.svg",nextSource:routility?"Rolimons":"RoUtility",valueLabel:"Value",
      value:price==null?"Unavailable":!routility&&!(Number(data.value)>0)?"Not valued":fmt(price),rap:data.rap==null?"Unavailable":fmt(data.rap),
      demand:Number.isInteger(demand)&&demand>=0&&demand<5?names[demand]:"Unknown",badges};
  }
  function attachInfo(host,id,getItem,{sourceButtonId=id+'Source',nameId=id+'Name'}={}){
    const node=document.createElement('div');node.className='trade-item-info';node.id=id;node.hidden=true;
    node.setAttribute('role','dialog');node.setAttribute('aria-modal','false');node.setAttribute('aria-labelledby',nameId);
    node.innerHTML=`<div class="trade-item-info-heading"><div class="trade-item-info-name" id="${nameId}" data-info="name"></div><div class="trade-item-info-badges" data-info="badges" aria-label="Item badges"></div></div>
      <div class="trade-item-info-source"><button id="${sourceButtonId}" data-info="sourceButton" type="button" aria-label="Show values from RoUtility"><img class="source-icon" data-info="icon" alt="" width="13" height="13"></button><span data-info="source"></span></div>
      <dl><dt data-info="valueLabel">Value</dt><dd data-info="value"></dd><dt>RAP</dt><dd data-info="rap"></dd><dt>Demand</dt><dd data-info="demand"></dd></dl>
      <div class="trade-item-info-error" data-info="error" role="status" hidden>Could not change source. Try again.</div>`;
    document.body.append(node);
    return TradeItemInfo.attach(host,node,{details:id=>itemDetails(getItem(id)),
      async changeSource(){const before=state.displayValueBasis;await rotateDisplayBasis();return before!==state.displayValueBasis;},
      spinSource:()=>spinSource(sourceButtonId)});
  }
  root.TradeCellUI={sides,preview,itemDetails,attachInfo};
})(globalThis);
