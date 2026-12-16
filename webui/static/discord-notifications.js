/* Settings shared by Market and Trades. Only destination IDs and labels reach this view. */
window.DiscordNotifications = (() => {
  "use strict";
  const features = {default:"Default channel", poster:"Ad Poster", trade_alerts:"Trade Alerts",
                    adurite:"Adurite Deals", trades:"Limdex Trades"};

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
    const legacyHint = element("p", "discord-notice", "These fields are inactive after switching to shared channels.");
    legacyHint.hidden = true;
    legacy.querySelector("summary").after(legacyHint);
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
    async function save(action, data={}, reopen=false){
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
      refresh(result.error || (action==="start" ? "" : result.message), !!result.error, reopen);
    }
    async function refresh(message="", error=false, reopen=false){
      clearTimeout(timer);
      const request = ++serial;
      try{
        const state = await api("status");
        if(request!==serial) return;
        if(state.error || !Array.isArray(state.destinations)) throw Error();
        // Keep the cancel button stable while waiting for the browser.
        if(!state.pending || !body.querySelector(".discord-pending:not(:disabled)")) render(state, reopen);
        const feedback = state.pending || state.message==="Discord connected." ? "" : state.message;
        notice(message || feedback, error);
        if(state.pending) timer = setTimeout(()=>refresh(), 1200);
      }catch{
        if(request!==serial) return;
        body.replaceChildren(button("Retry", ()=>refresh()));
        notice(message || "Could not check Discord settings.", true);
      }
    }
    function channelRow(channel, isDefault){
      const row = element("div", "discord-row");
      row.setAttribute("role", "group");
      row.setAttribute("aria-label", channel.label);
      const name = element("strong", "discord-name", channel.label);
      name.title = "Channel " + channel.id;
      const meta = element("div", "discord-meta");
      meta.append(name);
      if(isDefault) meta.append(element("small", "", "Default for Market and Trades"));
      const test = button("Send test alert", ()=>save("test", {id:channel.id}));
      const manage = button("Manage", ()=>{
        const input = element("input");
        input.type = "text";
        input.value = channel.label;
        input.maxLength = 48;
        input.setAttribute("aria-label", "Local channel label");
        const restore = ()=>{ row.replaceChildren(meta, test, manage); manage.focus(); };
        const rename = ()=>save("label", {id:channel.id, label:input.value.trim()});
        const remove = button("Disconnect", ()=>{
          row.replaceChildren(element("span", "discord-meta", "Disconnect " + channel.label + " from both apps?"),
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
      row.append(meta, test, manage);
      return row;
    }

    function assignments(state, reopen){
      const details = element("details", "discord-routes");
      const routes = state.routes || {};
      const missing = !state.default || Object.values(routes).includes("");
      details.open = missing || reopen;
      details.append(element("summary", "", "Channel assignments"));
      for(const [feature, title] of Object.entries(features)){
        const label = element("label", "discord-route", title);
        const select = element("select");
        const isDefault = feature==="default";
        const id = isDefault ? state.default : routes[feature];
        if(id===""){
          const off = new Option("Disconnected", "off");
          off.disabled = true;
          select.add(off);
        }
        if(!isDefault) select.add(new Option("Use default", ""));
        for(const dest of state.destinations){
          const ambiguous = state.destinations.some(other=>other.id!==dest.id && other.label===dest.label);
          select.add(new Option(ambiguous ? dest.label + " · " + dest.id : dest.label, dest.id));
        }
        select.value = id==="" ? "off" : (id || "");
        select.dataset.feature = feature;
        select.addEventListener("change", ()=>save("route", {feature, id:select.value}, true));
        label.append(select);
        details.append(label);
      }
      return details;
    }

    function render(state, reopen){
      body.replaceChildren();
      const connected = state.destinations.length>0;
      legacyHint.hidden = !(state.configured || connected);
      for(const channel of state.destinations) body.append(channelRow(channel, channel.id===state.default));
      const bar = element("div", "discord-row");
      if(state.pending){
        bar.append(element("span", "discord-meta", state.message || "Finish connecting in your browser."),
                   button("Cancel", ()=>save("cancel"), "discord-pending"));
      }else if(state.available){
        if(!connected) bar.append(element("span", "discord-meta", "Use one alert channel for Market and Trades."));
        bar.append(button(connected ? "Add channel" : "Connect Discord", ()=>save("start"), connected ? "" : "btn-primary"));
      }else{
        bar.append(element("span", "discord-meta", "Discord setup is unavailable in this build."));
      }
      if(state.pending) body.querySelectorAll("button").forEach(btn=>btn.disabled=true);
      body.append(bar);
      if(connected && !state.pending && (state.destinations.length>1 || !state.default || Object.keys(state.routes || {}).length)){
        body.append(assignments(state, reopen));
      }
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
