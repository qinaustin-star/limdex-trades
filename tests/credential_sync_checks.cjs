'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
let onChanged;
let onClick, cookiePresent=true, hostState="ok";
const messages=[], titles=[], badges=[];
const listener={addListener(){}};
const context={console:{log(){}},fetch:async()=>({ok:true,json:async()=>({id:1000})}),navigator:{userAgent:'offline-test'},
  chrome:{action:{setBadgeBackgroundColor(){},setBadgeText({text}){badges.push(text)},
    setTitle({title}){titles.push(title)},onClicked:{addListener(fn){onClick=fn;}}},
    storage:{local:{set(){}}},runtime:{onInstalled:listener,onStartup:listener,
      getManifest:()=>({version:"fixture"}),
      sendNativeMessage:async(host,payload)=>{
        messages.push({host,payload});
        if(hostState==="unavailable") throw new Error("fixture host unavailable");
        return {ok:hostState==="ok",updated:["user_id"]};
      }},
    cookies:{get:async({name})=>cookiePresent ? {value:`fixture-${name}`} : null,getAll:async()=>[],
      onChanged:{addListener(fn){onChanged=fn;}}}}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../extension/background.js'),'utf8'),context);
(async()=>{
  for(const name of ['_RoliData','_RoliVerification']){
    await onChanged({removed:false,cookie:{name,domain:'.rolimons.com'}});
    assert.equal(messages.length,name==='_RoliData'?1:2,'Rolimons rotation must sync immediately');
  }
  await onChanged({removed:true,cookie:{name:'_RoliData',domain:'.rolimons.com'}});
  await onChanged({removed:false,cookie:{name:'_RoliData',domain:'notrolimons.com'}});
  assert.equal(messages.length,2,'Only allowed provider rotations may trigger sync');
  assert.equal(messages[0].payload.roli_data,'fixture-_RoliData');
  assert.equal(Object.hasOwn(messages[0].payload,'routility_cookie'),false);
  assert.equal(titles.at(-1),"Credentials synced");
  cookiePresent=false;
  await onClick();
  assert.equal(titles.at(-1),"Credential Sync: Sign in to Roblox");
  assert.equal(badges.at(-1),"!");
  assert.equal(messages.length,2);
  cookiePresent=true;
  hostState="unavailable";
  await onClick();
  assert.equal(titles.at(-1),"Credential Sync: Host unavailable");
  assert.equal(badges.at(-1),"ERR");
  hostState="rejected";
  await onClick();
  assert.equal(titles.at(-1),"Credential Sync: Host rejected update");
  hostState="ok";
  await onClick();
  assert.equal(titles.at(-1),"Credentials synced");
  assert.equal(badges.at(-1),"OK");
  console.log('credential sync checks OK');
})().catch(e=>{console.error(e);process.exitCode=1});
