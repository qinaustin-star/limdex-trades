/* Pointer reordering for the Ad Poster loop. Nothing is saved until release. */
(function(root){
  "use strict";
  function attach(host, options){
    const doc = host.ownerDocument;
    const win = doc.defaultView;
    const scroller = options.scroller || host.closest("main") || doc.scrollingElement;
    let drag = null, frame = 0, suppressClick = false;

    function rows(){ return [...host.querySelectorAll(".loop-row")]; }
    function cancel(){
      if(!drag) return;
      const previous = drag;
      drag = null;
      win.cancelAnimationFrame(frame);
      previous.row.classList.remove("is-dragging");
      previous.ghost?.remove();
      previous.marker?.remove();
      doc.body.classList.remove("loop-dragging", "loop-copying");
      if(host.hasPointerCapture(previous.pointerId)) host.releasePointerCapture(previous.pointerId);
      previous.render?.();
    }
    function deferRender(render){
      if(!drag) return false;
      if(drag.scope !== options.scope()){ cancel(); return false; }
      drag.render = render;
      return true;
    }
    function copyMode(copy){
      if(!drag) return;
      drag.copy = copy;
      drag.ghost?.classList.toggle("is-copy", copy);
      doc.body.classList.toggle("loop-copying", !!drag.ghost && copy);
    }
    function place(){
      if(!drag?.ghost) return;
      const d = drag;
      d.ghost.style.left = Math.max(0, Math.min(win.innerWidth - d.width, d.x - d.offsetX)) + "px";
      d.ghost.style.top = (d.y - d.offsetY) + "px";
      const bounds = host.getBoundingClientRect();
      const scrollBounds = scroller.getBoundingClientRect();
      const visibleTop = Math.max(0, scrollBounds.top);
      const visibleBottom = Math.min(win.innerHeight, scrollBounds.bottom);
      d.valid = d.x >= bounds.left - 24 && d.x <= bounds.right + 24 &&
        d.y >= Math.max(bounds.top - 24, visibleTop) && d.y <= Math.min(bounds.bottom + 24, visibleBottom);
      d.marker.hidden = !d.valid;
      if(!d.valid) return;
      const cards = rows().map(row=>({row, rect:row.getBoundingClientRect()}));
      if(!cards.length){ d.valid = false; d.marker.hidden = true; return; }
      // The nearest card works in gaps, in a single column, and in the grid.
      const distance = r => Math.hypot(Math.max(r.left - d.x, 0, d.x - r.right),
                                      Math.max(r.top - d.y, 0, d.y - r.bottom));
      let nearest = cards[0];
      for(const card of cards) if(distance(card.rect) < distance(nearest.rect)) nearest = card;
      const r = nearest.rect;
      const grid = cards.some((card,i)=>i > 0 && Math.abs(card.rect.top - cards[i - 1].rect.top) < 8);
      const after = grid ? d.x > (r.left + r.right)/2 : d.y > (r.top + r.bottom)/2;
      const index = cards.indexOf(nearest) + (after ? 1 : 0);
      d.beforeKey = cards[index]?.row.dataset.tradeKey ?? null;
      Object.assign(d.marker.style, grid ? {
        left:((after ? r.right : r.left) + (after ? 3 : -6)) + "px", top:r.top + "px", width:"3px", height:r.height + "px",
      } : {
        left:r.left + "px", top:((after ? r.bottom : r.top) + (after ? 3 : -6)) + "px", width:r.width + "px", height:"3px",
      });
    }
    function scrollFrame(){
      if(!drag?.ghost) return;
      if(!drag.row.isConnected){ cancel(); return; }
      const rect = scroller.getBoundingClientRect();
      const top = Math.max(0, rect.top) + (options.scrollInsetTop ?? 58);
      const bottom = Math.min(win.innerHeight, rect.bottom);
      const edge = 48;
      let speed = 0;
      if(drag.x >= rect.left && drag.x <= rect.right){
        if(drag.y < top + edge) speed = -Math.min(12, Math.max(0, (top + edge - drag.y)/4));
        else if(drag.y > bottom - edge) speed = Math.min(12, (drag.y - bottom + edge)/4);
      }
      if(speed){ scroller.scrollTop += speed; place(); }
      frame = win.requestAnimationFrame(scrollFrame);
    }
    function begin(){
      const d = drag, rect = d.row.getBoundingClientRect();
      d.width = rect.width;
      d.ghost = d.row.cloneNode(true);
      d.ghost.classList.add("loop-drag-ghost");
      d.ghost.classList.remove("is-editing");
      d.ghost.style.width = rect.width + "px";
      d.ghost.setAttribute("aria-hidden", "true");
      d.ghost.inert = true;
      d.ghost.removeAttribute("id");
      d.ghost.removeAttribute("data-trade-key");
      d.ghost.removeAttribute("data-render-key");
      d.ghost.querySelectorAll("[id]").forEach(el=>el.removeAttribute("id"));
      d.marker = doc.createElement("div");
      d.marker.className = "loop-drop-marker";
      d.marker.setAttribute("aria-hidden", "true");
      doc.body.append(d.ghost, d.marker);
      d.row.classList.add("is-dragging");
      doc.body.classList.add("loop-dragging");
      doc.getSelection()?.removeAllRanges();
      host.setPointerCapture(d.pointerId);
      copyMode(d.copy);
      place();
      frame = win.requestAnimationFrame(scrollFrame);
    }
    host.addEventListener("pointerdown", event=>{
      if(event.button !== 0 || !event.isPrimary || event.pointerType === "touch" ||
         options.disabled?.() || event.target.closest("button,input,select,textarea,a,summary")) return;
      const row = event.target.closest(".loop-row");
      if(!row || row.parentElement !== host) return;
      cancel();
      const rect = row.getBoundingClientRect();
      drag = {row, key:row.dataset.tradeKey, pointerId:event.pointerId, startX:event.clientX, startY:event.clientY,
        x:event.clientX, y:event.clientY, offsetX:event.clientX - rect.left, offsetY:event.clientY - rect.top,
        copy:event.ctrlKey, valid:false, scope:options.scope()};
    });
    doc.addEventListener("pointermove", event=>{
      if(!drag || event.pointerId !== drag.pointerId) return;
      if(drag.scope !== options.scope()){ cancel(); return; }
      if(!(event.buttons & 1)){ cancel(); return; }
      drag.x = event.clientX;
      drag.y = event.clientY;
      drag.copy = event.ctrlKey;
      if(!drag.ghost && Math.hypot(drag.x - drag.startX, drag.y - drag.startY) < 6) return;
      if(!drag.ghost) begin();
      event.preventDefault();
      copyMode(event.ctrlKey);
      place();
    }, {passive:false});
    doc.addEventListener("pointerup", event=>{
      if(!drag || event.pointerId !== drag.pointerId) return;
      const d = drag;
      if(d.scope !== options.scope()){ cancel(); return; }
      if(d.ghost){
        d.x = event.clientX; d.y = event.clientY;
        place();
        event.preventDefault();
        suppressClick = true;
        win.setTimeout(()=>{ suppressClick = false; }, 0);
      }
      cancel();
      if(d.ghost && d.valid) options.onDrop(d.key, d.beforeKey, event.ctrlKey);
    });
    doc.addEventListener("pointercancel", event=>{ if(event.pointerId === drag?.pointerId) cancel(); });
    host.addEventListener("lostpointercapture", ()=>cancel());
    host.addEventListener("dragstart", event=>event.preventDefault());
    doc.addEventListener("click", event=>{
      if(suppressClick){ event.preventDefault(); event.stopImmediatePropagation(); }
    }, true);
    doc.addEventListener("keydown", event=>{
      if(!drag) return;
      if(event.key === "Escape"){ event.preventDefault(); cancel(); }
      else if(event.key === "Control") copyMode(true);
    });
    doc.addEventListener("keyup", event=>{ if(event.key === "Control") copyMode(false); });
    host.addEventListener("keydown", event=>{
      if(!event.target.matches(".loop-row") || drag?.ghost) return;
      options.onKey?.(event.target.dataset.tradeKey, event);
    });
    host.addEventListener("scroll", place, true);
    scroller.addEventListener("scroll", place);
    win.addEventListener("resize", cancel);
    win.addEventListener("blur", cancel);
    return {cancel, deferRender};
  }
  root.TradeLoopDrag = {attach};
})(typeof globalThis !== "undefined" ? globalThis : this);
