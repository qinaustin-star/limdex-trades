/* Public market labels shared by the item detail views in both desktop apps. */
(function(root){
  'use strict';
  const levels=['Terrible','Low','Normal','High','Amazing'];
  const labels=new Map([...levels,'Very Low','Very High','Rare','Demand Rare','Low Demand Rare'].map(label=>[label.toLowerCase(),label]));
  function demandLabel(raw){
    if(raw==null||raw===''||typeof raw==='boolean')return 'Unknown';
    const text=String(raw).trim().replace(/\s+/g,' ');
    if(/^[0-4](?:\.0+)?$/.test(text))return levels[Number(text)];
    return labels.get(text.toLowerCase())||'Unknown';
  }
  function demandLevel(raw){
    const label=demandLabel(raw);
    if(label==='Very Low')return 0;
    if(label==='Very High')return 4;
    return levels.indexOf(label);
  }
  function averageDemand(raw){
    if(raw==null||raw===''||typeof raw==='boolean'||raw===-1||raw==='-1')return '\u2014';
    return String(raw);
  }
  root.ItemMarket={demandLabel,demandLevel,averageDemand};
})(globalThis);
