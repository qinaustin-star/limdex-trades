/* Trades sends all notifications to one of the shared Discord channels. */
window.DiscordNotifications = (() => {
  "use strict";

  function element(tag, className, text){
    const node = document.createElement(tag);
    if(className) node.className = className;
    if(text) node.textContent = text;
    return node;
  }

  function button(text, action, style=""){
    const btn = element("button", "btn " + style, text);
    btn.type = "button";
    btn.addEventListener("click", action);
    return btn;
  }

  let stopPolling;
  function mount(group){
    if(!group || group.querySelector(".discord-connect")) return;
    group.classList.add("discord-settings");
    const legacy = element("details", "discord-legacy");
    legacy.append(element("summary", "", "Advanced bot settings"), ...Array.from(group.children).slice(1));
    legacy.hidden = true;
    const panel = element("div", "discord-connect");
    const body = element("div", "discord-controls");
    const status = element("div", "discord-notice");
    status.setAttribute("role", "status");
    panel.append(body, status);
    group.append(panel, legacy);

    let timer, serial = 0, saving = false;
    function stop(){
      clearTimeout(timer);
      serial++;
      saving = false;
    }
    function notice(text, error=false){
      status.textContent = text || "";
      status.classList.toggle("error", error);
    }
    async function api(action, data){
      const options = {cache:"no-store", signal:AbortSignal.timeout(action==="test" ? 20000 : 10000)};
      if(data) Object.assign(options, {method:"POST", headers:{"Content-Type":"application/json"},
                                       body:JSON.stringify(data)});
      const response = await fetch("/api/discord/connect/" + action, options);
      const result = await response.json();
      if(!response.ok || result.ok===false) return {error:result.message || "Discord settings unavailable."};
      return result;
    }
    async function save(action, data={}){
      if(saving) return;
      saving = true;
      clearTimeout(timer);
      const request = ++serial;
      body.querySelectorAll("button,select,input").forEach(node=>node.disabled=true);
      notice(action==="test" ? "Sending test alert…" : "");
      let result;
      try{ result = await api(action, data); }
      catch{ result = {error:action==="test" ? "Delivery unknown. Check Discord before retrying." : "Could not confirm the change."}; }
      if(request!==serial) return;
      saving = false;
      const refreshed = await refresh(result.error || (action==="start" ? "" : result.message), !!result.error);
      if(refreshed && action==="route" && group.open){
        body.querySelector("select")?.focus({preventScroll:true});
      }
    }
    async function refresh(message="", error=false){
      clearTimeout(timer);
      const request = ++serial;
      try{
        const state = await api("status");
        if(request!==serial) return;
        if(state.error || !Array.isArray(state.destinations)) throw Error();
        // Keep the cancel button stable while waiting for the browser.
        if(!state.pending || !body.querySelector(".discord-pending:not(:disabled)")) render(state);
        const feedback = state.pending || state.message==="Discord connected." ? "" : state.message;
        notice(message || feedback, error);
        if(state.pending) timer = setTimeout(()=>refresh(), 1200);
        return true;
      }catch{
        if(request!==serial) return;
        legacy.hidden = false;
        body.replaceChildren(button("Retry", ()=>refresh()));
        notice(message || "Could not check Discord settings.", true);
      }
    }
    function channelRow(state){
      const row = element("div", "discord-row");
      const select = element("select", "discord-meta discord-channel");
      select.setAttribute("aria-label", "Trades alert channel");
      select.dataset.feature = "trades";
      const channels = state.destinations;
      const label = channel=>channels.some(other=>other.id!==channel.id && other.label===channel.label)
        ? channel.label + " · " + channel.id : channel.label;
      const shared = channels.find(item=>item.id===state.default);
      const pinned = state.routes?.trades;
      // An empty route is explicitly disconnected. Only a missing route follows the default.
      const channel = pinned===undefined ? shared : channels.find(item=>item.id===pinned);
      if(!channel){
        const off = new Option("Disconnected", "off");
        off.disabled = true;
        select.add(off);
      }
      if(shared){
        select.add(new Option("★ " + label(shared) + " · Default", ""));
      }
      for(const item of channels){
        // Keep an existing pin visible even when the shared default later moves onto it.
        if(item!==shared || pinned===item.id) select.add(new Option(label(item), item.id));
      }
      if(state.available) select.add(new Option("Connect another channel…", "connect"));
      select.value = channel ? (pinned ?? "") : "off";
      select.title = select.selectedOptions[0].text;
      select.addEventListener("change", ()=>{
        if(select.value==="connect") save("start");
        else save("route", {feature:"trades", id:select.value});
      });
      row.append(select);
      if(!channel) return row;

      const test = button("Send test alert", ()=>save("test", {id:channel.id}));
      const manage = button("Manage", ()=>{
        const input = element("input");
        input.type = "text";
        input.value = channel.label;
        input.maxLength = 48;
        input.setAttribute("aria-label", "Local channel label");
        const restore = ()=>{ row.replaceChildren(select, test, manage); manage.focus(); };
        const rename = ()=>save("label", {id:channel.id, label:input.value.trim()});
        const remove = button("Disconnect", ()=>{
          row.replaceChildren(element("span", "discord-meta", "Disconnect " + label(channel) + " from both apps?"),
                              button("Cancel", restore), button("Disconnect", ()=>save("disconnect", {id:channel.id}), "btn-danger"));
          row.querySelector("button").focus();
        }, "btn-ghost");
        input.addEventListener("keydown", event=>{
          if(event.key==="Enter" && !event.isComposing){ event.preventDefault(); rename(); }
          if(event.key==="Escape"){ event.stopPropagation(); restore(); }
        });
        row.replaceChildren(input, button("Save label", rename, "btn-primary"), button("Cancel", restore), remove);
        input.select();
      }, "btn-ghost");
      row.append(test, manage);
      return row;
    }

    function render(state){
      const connected = state.destinations.length>0;
      // Shared channels permanently supersede the bot, even after disconnect.
      // Keep saved values available to clear without inviting new setup.
      const migrated = state.configured || connected;
      legacy.hidden = migrated && !Array.from(legacy.querySelectorAll("input")).some(el=>el.value);
      legacy.querySelector("summary").textContent = migrated ? "Saved bot settings (inactive)" : "Advanced bot settings";
      if(connected && !state.pending){
        body.replaceChildren(channelRow(state));
        return;
      }
      const bar = element("div", "discord-row");
      if(state.pending){
        bar.append(element("span", "discord-meta", state.message || "Finish connecting in your browser."),
                   button("Cancel", ()=>save("cancel"), "discord-pending"));
      }else if(state.available){
        bar.append(button("Connect Discord", ()=>save("start"), "btn-primary"));
      }else{
        bar.append(element("span", "discord-meta", "Discord setup is unavailable in this build."));
      }
      body.replaceChildren(bar);
    }

    group.addEventListener("toggle", ()=>{
      stop();
      if(!group.isConnected || !group.open){
        legacy.open = false;
        return;
      }
      stopPolling = stop;
      body.replaceChildren();
      notice("Checking Discord…");
      refresh();
    });
  }
  function close(){
    stopPolling?.();
    const group = document.querySelector(".discord-settings");
    if(group) group.open = false;
    stopPolling = null;
  }
  return {mount, close};
})();
