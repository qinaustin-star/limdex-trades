/* Delayed trade-item details, using the catalog already loaded by the app. */
(function(root){
  "use strict";
  function attach(host, tooltip, options){
    const doc = host.ownerDocument, win = doc.defaultView;
    const fields = Object.fromEntries([...tooltip.querySelectorAll("[data-info]")].map(el=>[el.dataset.info,el]));
    let target = null, showTimer = 0, hideTimer = 0, pointerDown = false, changingSource = false, badgeSignature = "";

    function hasFocus(){ return doc.activeElement === target || tooltip.contains(doc.activeElement); }

    function hide(){
      win.clearTimeout(showTimer);
      win.clearTimeout(hideTimer);
      showTimer = hideTimer = 0;
      if(target){
        const ids = (target.getAttribute("aria-describedby") || "").split(/\s+/).filter(id=>id && id !== tooltip.id);
        if(ids.length) target.setAttribute("aria-describedby", ids.join(" "));
        else target.removeAttribute("aria-describedby");
      }
      tooltip.hidden = true;
      fields.error.hidden = true;
      target = null;
    }
    function blocked(){
      return pointerDown || doc.body.classList.contains("loop-dragging") ||
        !!doc.querySelector('.modal-back.open') || !!doc.querySelector('.queue-action-menu:not([hidden])');
    }
    function show(){
      showTimer = 0;
      if(!target?.isConnected || !host.contains(target) || blocked()){ hide(); return; }
      if(!target.matches(":hover") && !tooltip.matches(":hover") && !hasFocus()){ hide(); return; }
      const data = options.details(target.dataset.loopItem);
      if(!data){ hide(); return; }
      // Catalog text is never interpreted as markup.
      for(const key of ["name","source","valueLabel","value","rap","demand"]) fields[key].textContent = data[key];
      if(fields.usd){
        fields.usd.textContent=data.usd||'Unavailable';
        fields.usd.hidden=fields.usd.previousElementSibling.hidden=false;
      }
      fields.icon.src = data.icon;
      fields.sourceButton.setAttribute("aria-label", "Show values and demand from " + data.nextSource);
      const signature = JSON.stringify(data.badges || []);
      if(signature !== badgeSignature){
        badgeSignature = signature;
        const badges = (data.badges || []).map(badge=>{
          const span = doc.createElement("span"), icon = doc.createElement("img");
          span.className = "item-badge";
          span.dataset.badge = badge.key;
          span.setAttribute("role", "img");
          span.setAttribute("aria-label", badge.label + ": " + badge.description);
          span.title = badge.label + "\n" + badge.description;
          icon.src = badge.icon;
          icon.alt = "";
          icon.width = 15;
          icon.height = 15;
          span.append(icon);
          return span;
        });
        fields.badges.replaceChildren(...badges);
      }
      tooltip.hidden = false;
      const anchor = target.getBoundingClientRect(), box = tooltip.getBoundingClientRect();
      const gap = 8;
      const left = Math.max(gap, Math.min((anchor.left + anchor.right - box.width)/2, win.innerWidth - box.width - gap));
      const below = anchor.bottom + gap;
      const top = below + box.height <= win.innerHeight - gap ? below : anchor.top - box.height - gap;
      tooltip.style.left = left + "px";
      tooltip.style.top = Math.max(gap, Math.min(top, win.innerHeight - box.height - gap)) + "px";
      const ids = new Set((target.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean));
      ids.add(tooltip.id);
      target.setAttribute("aria-describedby", [...ids].join(" "));
    }
    function schedule(item, immediate = false){
      if(!item || !host.contains(item) || blocked()) return;
      win.clearTimeout(hideTimer);
      if(target === item && (!tooltip.hidden || showTimer)) return;
      immediate = immediate || !tooltip.hidden;
      hide();
      target = item;
      if(immediate) show();
      else showTimer = win.setTimeout(show, 100);
    }
    function leave(){
      win.clearTimeout(showTimer);
      showTimer = 0;
      win.clearTimeout(hideTimer);
      hideTimer = win.setTimeout(hide, 120);
    }
    host.addEventListener("pointerover", event=>{
      if(event.pointerType === "touch") return;
      const item = event.target.closest("[data-loop-item]");
      if(item && !item.contains(event.relatedTarget)) schedule(item);
    });
    host.addEventListener("pointerout", event=>{
      if(!target || !target.contains(event.target) || target.contains(event.relatedTarget) || tooltip.contains(event.relatedTarget)) return;
      if(doc.activeElement !== target) leave();
    });
    host.addEventListener("focusin", event=>{
      const item = event.target.closest("[data-loop-item]");
      if(item) schedule(item, true);
    });
    host.addEventListener("focusout", event=>{
      if(target?.contains(event.target) && !tooltip.contains(event.relatedTarget)) hide();
    });
    host.addEventListener("keydown", event=>{
      if(event.key === "Tab" && !event.shiftKey && event.target === target && !tooltip.hidden){
        event.preventDefault();
        fields.sourceButton.focus({preventScroll:true});
      }
    });
    tooltip.addEventListener("keydown", event=>{
      if(event.key !== "Tab" || event.target !== fields.sourceButton || !target) return;
      const anchor = target;
      if(event.shiftKey){ event.preventDefault(); anchor.focus({preventScroll:true}); }
      else { anchor.focus({preventScroll:true}); hide(); }
    });
    tooltip.addEventListener("focusin", ()=>win.clearTimeout(hideTimer));
    tooltip.addEventListener("focusout", event=>{
      if(!tooltip.contains(event.relatedTarget) && event.relatedTarget !== target) hide();
    });
    fields.sourceButton.addEventListener("click", async ()=>{
      if(changingSource || !target) return;
      changingSource = true;
      fields.sourceButton.setAttribute("aria-disabled", "true");
      fields.sourceButton.setAttribute("aria-busy", "true");
      fields.error.hidden = true;
      try{
        const changed = await options.changeSource();
        fields.error.hidden = changed;
        if(target){
          show();
          if(changed) options.spinSource();
        }
      }catch{ if(target) fields.error.hidden = false; }
      finally{
        changingSource = false;
        fields.sourceButton.removeAttribute("aria-disabled");
        fields.sourceButton.removeAttribute("aria-busy");
      }
    });
    tooltip.addEventListener("pointerenter", ()=>win.clearTimeout(hideTimer));
    tooltip.addEventListener("pointerleave", event=>{ if(!hasFocus() && !target?.contains(event.relatedTarget)) leave(); });
    doc.addEventListener("pointerdown", event=>{
      if(tooltip.contains(event.target)){ win.clearTimeout(hideTimer); return; }
      pointerDown = true;
      hide();
    }, true);
    doc.addEventListener("pointerup", ()=>{ pointerDown = false; }, true);
    doc.addEventListener("pointercancel", ()=>{ pointerDown = false; hide(); }, true);
    doc.addEventListener("contextmenu", hide, true);
    doc.addEventListener("keydown", event=>{
      if(event.key === "Escape" && target){
        const visible = !tooltip.hidden;
        if(tooltip.contains(doc.activeElement)) target.focus({preventScroll:true});
        hide();
        if(visible){ event.preventDefault(); event.stopPropagation(); }
      }
    }, true);
    doc.addEventListener("scroll", ()=>{
      if(!target) return;
      // A browser may scroll a newly hovered/focused item into view before
      // the delay elapses. Keep that pending hover, and reposition focus tips.
      if(hasFocus() && !blocked()) show();
      else if(!tooltip.hidden) hide();
    }, true);
    win.addEventListener("resize", hide);
    win.addEventListener("blur", ()=>{ pointerDown = false; hide(); });
    return {
      hide,
      refresh(){
        if(!target) return;
        if(!target.isConnected || !host.contains(target) || blocked()) hide();
        else if(!tooltip.hidden) show();
      },
    };
  }
  root.TradeItemInfo = {attach};
})(typeof globalThis !== "undefined" ? globalThis : this);
