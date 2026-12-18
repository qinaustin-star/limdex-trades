/* Drop detection exceptions use the same catalog and thumbnail cache as Add Trade. */
window.DropExclusions = (() => {
  function mount(host, initial) {
    const input = host.querySelector("input");
    const matches = host.querySelector(".drop-matches");
    const list = host.querySelector(".drop-selected");
    const details = host.closest("details");
    const selected = new Set(initial.map(String));
    const source = host.dataset.path === "routility_drop_detection.drop_whitelist" ? "routility" : "rolimons";
    const items = new Map();
    let timer, request, lookup;
    host.selectedIds = () => Array.from(selected, Number);

    function itemButton(id, remove) {
      const item = items.get(id);
      const name = item?.name || "ID " + id;
      const button = document.createElement("button");
      button.type = "button";
      button.className = remove ? "btn btn-ghost drop-chip" : "drop-match";
      button.title = name + " (" + id + ")";
      button.setAttribute("aria-label", (remove ? "Remove " : "Exclude ") + name);
      const thumb = item?.image_url;
      if (thumb && (/^https:\/\/([a-z0-9-]+\.)*rbxcdn\.com\//i.test(thumb) || /^\/(static|sample)\//.test(thumb))) {
        const art = document.createElement("img");
        art.alt = "";
        art.addEventListener("error", () => art.remove(), {once:true});
        art.src = img(thumb);
        button.append(art);
      }
      const text = document.createElement("span");
      text.textContent = name;
      button.append(text);
      const icon = remove ? "m6 6 12 12M18 6 6 18" : "M5 12h14M12 5v14";
      button.insertAdjacentHTML("beforeend", '<svg class="control-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="'+icon+'"/></svg>');
      button.onclick = () => {
        dismiss();
        if (remove) selected.delete(id);
        else selected.add(id);
        input.value = "";
        draw();
        input.focus({preventScroll:true});
        input.scrollIntoView({block:"nearest"});
        document.getElementById("settingsStatus").textContent = "";
      };
      return button;
    }

    function draw() {
      const index = Array.from(list.children).indexOf(document.activeElement);
      list.replaceChildren(...Array.from(selected, id => itemButton(id, true)));
      if (index >= 0) list.children[index]?.focus({preventScroll:true});
    }

    function dismiss() {
      clearTimeout(timer);
      request?.abort();
      matches.hidden = true;
      matches.replaceChildren();
    }

    async function search() {
      const query = input.value.trim();
      const {signal} = request = new AbortController();
      matches.textContent = "Searching…";
      matches.hidden = false;
      try {
        const params = new URLSearchParams({q:query, limit:20, exclusions:source, skip:[...selected].join(",")});
        const response = await fetch("/api/catalog/search?" + params, {signal});
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (!host.isConnected || signal.aborted) return;
        const choices = new Set();
        for (const item of data.rows) {
          const id = String(item.id);
          if (!/^[1-9]\d*$/.test(id) || !Number.isSafeInteger(Number(id)) || selected.has(id)) continue;
          items.set(id, item);
          choices.add(id);
        }
        matches.replaceChildren(...Array.from(choices, id => itemButton(id, false)));
        if (!choices.size) matches.textContent = "No more matches";
      } catch {
        if (!signal.aborted) matches.textContent = "Catalog unavailable. Try again.";
      }
    }
    function schedule() {
      dismiss();
      if (input.value.trim()) timer = setTimeout(search, 220);
    }
    input.addEventListener("input", schedule);
    input.addEventListener("click", () => {
      if (matches.hidden) { dismiss(); search(); }
    });
    host.addEventListener("focusout", e => {
      if (!host.contains(e.relatedTarget)) dismiss();
    });
    host.addEventListener("keydown", e => {
      const options = Array.from(matches.children);
      if (e.key === "Escape" && (!matches.hidden || input.value)) {
        e.stopPropagation();
        e.preventDefault();
        dismiss();
        input.value = "";
        input.focus();
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        if (e.target !== input && !matches.contains(e.target)) return;
        e.preventDefault();
        if (matches.hidden) { dismiss(); search(); return; }
        const next = options.indexOf(e.target) + (e.key === "ArrowDown" ? 1 : -1);
        (options[next] || input).focus();
      } else if (e.key === "Enter" && e.target === input && !e.isComposing) {
        e.preventDefault();
        if (options.length) options[0].click();
        else if (matches.hidden) { dismiss(); search(); }
      }
    });

    details.addEventListener("toggle", async () => {
      if (!details.open) { dismiss(); lookup?.abort(); return; }
      const ids = [...selected].filter(id => !items.has(id));
      if (!ids.length) return;
      const {signal} = lookup = new AbortController();
      try {
        const response = await fetch("/api/catalog/lookup?exclusions=" + source, {method:"POST", signal,
          headers:{"Content-Type":"application/json"}, body:JSON.stringify({ids})});
        if (!response.ok) return;
        const data = await response.json();
        if (signal.aborted || !host.isConnected) return;
        for (const row of data.rows) items.set(String(row.id), row);
        draw();
      } catch { /* Keep existing IDs visible and removable while offline. */ }
    });
    host.dispose = () => { dismiss(); lookup?.abort(); };
    draw();
  }
  return {mount};
})();
