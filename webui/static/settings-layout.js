/* Presentation only. No configuration keys or stored values are transformed. */
(function(root){
  "use strict";
  const categories=[
    ["Connections",["Roblox","Credentials","Discord"]],
    ["Generation",["Downgrade","Upgrade","Pricing"]],
    ["Drop Detection",["Rolimons Drop Detection","Routility Drop Detection"]],
    ["Sending",["Sender"]]
  ];
  function groups(legacy){
    if(!categories) return legacy.map(([title,paths])=>[title,[[null,paths]]]);
    const byTitle=new Map(legacy);
    return categories.map(([title,names])=>[title,names.map(name=>[name,byTitle.get(name)||[]])]);
  }
  const api={groups};
  if(typeof module==="object"&&module.exports) module.exports=api;
  else root.SettingsLayout=api;
})(typeof globalThis!=="undefined"?globalThis:this);
