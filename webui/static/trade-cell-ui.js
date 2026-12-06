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
  function preview(entry,getItem,{itemBadges=false}={}){
    const value=sides(entry);
    function side(pairs,robux,label){
      const ids=pairs.flatMap(([id,n])=>Array(Math.min(Number(n),4)).fill(String(id))).slice(0,4);
      const names=pairs.map(([id,n])=>`${getItem(String(id)).name}${n>1?` x ${n}`:""}`).join(", ");
      const description=label+": "+names+(robux?` + ${Number(robux).toLocaleString()} Robux`:"");
      const tiles=ids.map(id=>{
        const item=getItem(id),name=esc(item.name),art=item.image_url?
          `<img src="${esc(img(item.image_url))}" alt="" width="32" height="32" loading="lazy" decoding="async" onerror="this.classList.add('imgfail')"><span class="queue-placeholder" aria-hidden="true">?</span>`:
          '<span class="queue-placeholder" aria-hidden="true" style="display:grid">?</span>';
        const flags=itemBadges?ItemBadges.render(itemBadgesFor(item)):'';
        return `<span data-loop-item="${esc(id)}" role="img" tabindex="0" aria-label="${name}">${art}${flags?`<span class="queue-item-flags" aria-label="Item flags">${flags}</span>`:''}</span>`;
      }).join("");
      return `<div class="queue-side" role="group" aria-label="${esc(description)}"><div class="queue-items">${tiles}</div><div class="queue-money">${currency(robux)}</div></div>`;
    }
    return `<div class="queue-preview">${side(value.offer,value.offRobux,"Give")}<span class="queue-arrow" aria-label="for">&#8594;</span>${side(value.request,value.reqRobux,"Get")}</div>`;
  }
  const badgeNames={projected:["Projected","The RAP looks inflated, so treat it with care."],hyped:["Hyped","Lots of attention right now, so the price can swing."],
    hoarded:["Hoarded","A few owners hold most of the copies, so the price can swing."],rare:["Rare","Very few copies exist."],"ultra-rare":["Ultra Rare","One of the rarest limiteds, very few copies exist."]};
  function itemDetails(data){
    const id=String(data.id??data.asset_id),routility=state.displayValueBasis!=="rolimons_value",price=displayValue(data);
    const market=state.pricingCatalog?.[id],demand=routility?market?.demand:data.demand;
    const flags=new Set(itemBadgesFor(data));
    const badges=Object.keys(badgeNames).filter(key=>flags.has(key)&&(key!=="rare"||!flags.has("ultra-rare"))).map(key=>({key,label:badgeNames[key][0],description:badgeNames[key][1],icon:`/static/item-badges/${key}.png`}));
    return {name:data.name,source:routility?"RoUtility":"Rolimons",icon:routility?"/static/routility.png":"/static/rolimons.svg",nextSource:routility?"Rolimons":"RoUtility",valueLabel:"Value",
      value:routility?(market==null?'Unavailable':Number(market.value)>0?fmt(market.value):'Not valued'):price==null?'Unavailable':!(Number(data.value)>0)?'Not valued':fmt(price),
      rap:(routility?market?.rap??data.rap:data.rap)==null?'Unavailable':fmt(routility?market?.rap??data.rap:data.rap),
      usd:market?.usd!=null&&Number(market.usd)>0?PricingState.formatUsd(market.usd):'Unavailable',
      demand:ItemMarket.demandLabel(demand),badges};
  }
  function attachInfo(host,id,getItem,{sourceButtonId=id+'Source',nameId=id+'Name'}={}){
    const node=document.createElement('div');node.className='trade-item-info';node.id=id;node.hidden=true;
    node.setAttribute('role','dialog');node.setAttribute('aria-modal','false');node.setAttribute('aria-labelledby',nameId);
    node.innerHTML=`<div class="trade-item-info-heading"><div class="trade-item-info-name" id="${nameId}" data-info="name"></div><div class="trade-item-info-badges" data-info="badges" aria-label="Item badges"></div></div>
      <div class="trade-item-info-source"><button id="${sourceButtonId}" data-info="sourceButton" type="button" aria-label="Show values from RoUtility"><img class="source-icon" data-info="icon" alt="" width="13" height="13"></button><span data-info="source"></span></div>
      <dl><dt data-info="valueLabel">Value</dt><dd data-info="value"></dd><dt>RAP</dt><dd data-info="rap"></dd><dt aria-label="USD from RoUtility"><img class="trade-usd-source" src="/static/routility.png" alt="">USD</dt><dd data-info="usd"></dd><dt>Demand</dt><dd data-info="demand"></dd></dl>
      <div class="trade-item-info-error" data-info="error" role="status" hidden>Could not change source. Try again.</div>`;
    document.body.append(node);
    return TradeItemInfo.attach(host,node,{details:id=>itemDetails(getItem(id)),
      async changeSource(){const before=state.displayValueBasis;await rotateDisplayBasis();return before!==state.displayValueBasis;},
      spinSource:()=>spinSource(sourceButtonId)});
  }
  function nameParts(raw){
    const text=String(raw??''),match=/~(ROL-V|RT-V|RT-USD|CUS)~[1-9][0-9]*$/.exec(text);
    return match?{base:text.slice(0,match.index),suffix:{'ROL-V':'-R','RT-V':'-U','RT-USD':'-$','CUS':''}[match[1]]}:{base:text,suffix:''};
  }
  function displayName(raw){const {base,suffix}=nameParts(raw);return base+suffix;}
  function displayNames(rawNames){return new Map([...new Set(rawNames)].map(raw=>[raw,displayName(raw)]));}
  root.TradeCellUI={sides,preview,itemDetails,attachInfo,nameParts,displayName,displayNames};
})(globalThis);
