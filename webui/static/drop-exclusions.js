/* One searchable index per catalog while Settings is open. The four finder
   lists draw from the same pool as generation, including RoUtility aliases. */
window.SettingsItemPicker = (() => {
  let session;
  const validId = id => /^[1-9]\d*$/.test(id) && Number.isSafeInteger(Number(id));

  function catalog(source, signal) {
    const items = new Map(), attempted = new Set(), visible = new Set();
    let pending, timer;

    function load() {
      if (!pending) {
        pending = fetch("/api/catalog/picker?exclusions=" + source, {signal})
          .then(response => {
            if (!response.ok) throw new Error();
            return response.json();
          }).then(data => {
            for (const row of data.rows) {
              const id = String(row.id);
              if (!validId(id)) continue;
              const aliases = [row.acronym, ...(row.search_aliases || [])]
                .filter(Boolean).map(name => name.toLowerCase());
              items.set(id, {...row, aliases, term: row.name.toLowerCase()});
            }
          }).catch(error => {
            pending = null; // A later click retries a failed catalog.
            throw error;
          });
      }
      return pending;
    }

    function search(query, selected) {
      const groups = [[], [], [], [], []];
      for (const [id, item] of items) {
        if (selected.has(id)) continue;
        const rank = !query ? 4 : id === query ? 0 : item.aliases.includes(query) ? 1 :
          item.term === query ? 2 : item.aliases.some(a => a.includes(query)) ? 3 :
          item.term.includes(query) || id.includes(query) ? 4 : -1;
        if (rank >= 0 && groups[rank].length < 20) groups[rank].push(id);
        if (!query && groups[4].length === 20) break;
      }
      return groups.flat().slice(0, 20);
    }

    function setArt(button) {
      const thumb = items.get(button.dataset.item)?.image_url;
      if (!thumb || button.querySelector("img") ||
          !(/^https:\/\/([a-z0-9-]+\.)*rbxcdn\.com\//i.test(thumb) || /^\/(static|sample)\//.test(thumb))) return;
      const art = document.createElement("img");
      art.alt = "";
      art.addEventListener("error", () => art.remove(), {once:true});
      art.src = img(thumb);
      button.prepend(art);
    }

    // Wait for a pause in typing before fetching missing art. Names and
    // keyboard selection are available even if thumbnails never arrive.
    async function fetchArt() {
      const ids = new Set();
      for (const button of visible) {
        const id = button.dataset.item;
        if (items.has(id) && !items.get(id).image_url && !attempted.has(id)) ids.add(id);
      }
      if (!ids.size) return;
      ids.forEach(id => attempted.add(id));
      try {
        const response = await fetch("/api/catalog/lookup?exclusions=" + source, {method:"POST", signal,
          headers:{"Content-Type":"application/json"}, body:JSON.stringify({ids:[...ids]})});
        if (!response.ok) return;
        const data = await response.json();
        for (const row of data.rows) {
          const id = String(row.id);
          if (ids.has(id)) items.get(id).image_url = row.image_url;
        }
        visible.forEach(setArt);
      } catch { /* Art is optional. */ }
    }
    const observer = new IntersectionObserver(entries => {
      if (signal.aborted) return;
      for (const {target, isIntersecting} of entries) {
        if (isIntersecting && target.isConnected) {
          visible.add(target);
          setArt(target);
        } else visible.delete(target);
      }
      clearTimeout(timer);
      timer = setTimeout(fetchArt, 120);
    });
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      observer.disconnect();
      visible.clear();
    });

    function replace(container, buttons = []) {
      for (const button of container.children) {
        observer.unobserve(button);
        visible.delete(button);
      }
      container.replaceChildren(...buttons);
      buttons.forEach(button => observer.observe(button));
    }
    return {load, search, items, replace};
  }

  function mount(host, initial, index, signal) {
    const input = host.querySelector("input");
    const matches = host.querySelector(".drop-matches");
    const list = host.querySelector(".drop-selected");
    const details = host.closest("details");
    const body = document.getElementById("settingsBody");
    const selected = new Set(initial.map(String).filter(validId));
    let expanded = false, ready = false, loading = false;
    host.selectedIds = () => Array.from(selected, Number);

    function changed() {
      dismiss();
      input.value = "";
      draw();
      input.focus({preventScroll:true});
      input.scrollIntoView({block:"nearest"});
      document.getElementById("settingsStatus").textContent = "";
    }

    function itemButton(id, remove) {
      const name = index.items.get(id)?.name || "ID " + id;
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.item = id;
      button.className = remove ? "btn btn-ghost drop-chip" : "drop-match";
      button.title = name + " (" + id + ")";
      button.setAttribute("aria-label", (remove ? "Remove " : "Add ") + name);
      const text = document.createElement("span");
      text.textContent = name;
      button.append(text);
      const icon = remove ? "m6 6 12 12M18 6 6 18" : "M5 12h14M12 5v14";
      button.insertAdjacentHTML("beforeend", '<svg class="control-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="'+icon+'"/></svg>');
      button.onclick = () => {
        if (remove) selected.delete(id);
        else selected.add(id);
        changed();
      };
      return button;
    }

    function draw() {
      const limit = host.clientWidth ? Math.min(3, Math.max(1, Math.floor((host.clientWidth - 85) / 145))) : 3;
      const ids = [...selected];
      if (ids.length <= limit) expanded = false;
      const focus = document.activeElement;
      const buttons = (expanded ? ids : ids.slice(0, limit)).map(id => itemButton(id, true));
      index.replace(list, buttons);
      if (ids.length > limit) {
        const toggle = document.createElement("button");
        toggle.className = "btn btn-ghost drop-more";
        toggle.type = "button";
        toggle.textContent = expanded ? "Show less" : "+" + (ids.length - limit) + " more";
        toggle.setAttribute("aria-expanded", String(expanded));
        toggle.onclick = () => { expanded = !expanded; draw(); };
        list.append(toggle);
      }
      if (focus?.classList.contains("drop-more") && !focus.isConnected) list.querySelector(".drop-more")?.focus();
      if (focus?.dataset.item && !focus.isConnected) list.querySelector('[data-item="'+focus.dataset.item+'"]')?.focus();
    }

    function dismiss() {
      matches.hidden = true;
      index.replace(matches);
    }

    function position() {
      if (matches.hidden) return;
      const field = input.getBoundingClientRect(), bounds = body.getBoundingClientRect();
      if (field.bottom <= bounds.top || field.top >= bounds.bottom) return dismiss();
      const below = bounds.bottom - field.bottom - 5, above = field.top - bounds.top - 5;
      const up = below < 190 && above > below;
      matches.style.width = field.width + "px";
      matches.style.left = field.left + "px";
      matches.style.maxHeight = Math.min(190, Math.max(48, up ? above : below)) + "px";
      matches.style.top = (up ? field.top - matches.offsetHeight - 5 : field.bottom + 5) + "px";
    }

    async function preload() {
      if (ready || loading) return;
      loading = true;
      try {
        await index.load();
        if (signal.aborted) return;
        ready = true;
        draw();
        if (!matches.hidden) search();
      } catch {
        if (!signal.aborted && !matches.hidden) {
          const id = input.value.trim();
          if (validId(id) && !selected.has(id)) index.replace(matches, [itemButton(id, false)]);
          else matches.textContent = "Catalog unavailable. Try again.";
          position();
        }
      } finally {
        loading = false;
      }
    }

    function search() {
      matches.hidden = false;
      if (!ready) {
        index.replace(matches);
        matches.textContent = "Searching…";
        preload();
      } else {
        const query = input.value.trim().toLowerCase();
        const ids = index.search(query, selected);
        if (!ids.length && validId(query) && !selected.has(query)) ids.push(query);
        index.replace(matches, ids.map(id => itemButton(id, false)));
        matches.scrollTop = 0;
        if (!ids.length) matches.textContent = "No more matches";
      }
      position();
    }

    input.addEventListener("paste", e => {
      const text = e.clipboardData?.getData("text/plain")?.trim();
      if (!text || !/^[\d,;\s]+$/.test(text)) return;
      const ids = text.split(/[,;\s]+/).filter(Boolean);
      if (ids.length < 2) return;
      e.preventDefault();
      if (!ids.every(validId)) {
        document.getElementById("settingsStatus").textContent = "Invalid item ID.";
        return;
      }
      ids.forEach(id => selected.add(id));
      changed();
    });
    input.addEventListener("input", () => input.value.trim() ? search() : dismiss());
    input.addEventListener("click", search);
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
        if (matches.hidden) { search(); return; }
        const next = options.indexOf(e.target) + (e.key === "ArrowDown" ? 1 : -1);
        (options[next] || input).focus();
      } else if (e.key === "Enter" && e.target === input && !e.isComposing) {
        e.preventDefault();
        // Enter on a result button still selects it. A typed ID is exact.
        const query = input.value.trim();
        if (/^\d+$/.test(query)) {
          if (!validId(query)) {
            document.getElementById("settingsStatus").textContent = "Invalid item ID.";
            return;
          }
          if (selected.has(query)) { dismiss(); input.value = ""; return; }
          selected.add(query);
          changed();
        } else if (query && options.length) options[0].click();
        else if (matches.hidden) search();
      }
    });
    details.addEventListener("toggle", () => {
      if (!details.open) return dismiss();
      draw();
      preload();
    });
    body.addEventListener("scroll", position, {signal});
    window.addEventListener("resize", () => {
      if (details.open) { draw(); position(); }
    }, {signal});
    draw();
  }

  function close() {
    session?.abort();
  }
  function mountAll(root, get) {
    close();
    session = new AbortController();
    const catalogs = new Map();
    for (const host of root.querySelectorAll(".drop-picker")) {
      const path = host.dataset.path;
      const source = path.startsWith("finders.") ? "finders" :
        path.startsWith("routility_") ? "routility" : "rolimons";
      if (!catalogs.has(source)) catalogs.set(source, catalog(source, session.signal));
      host.closest("details").classList.add("drop-group");
      mount(host, get(path) || [], catalogs.get(source), session.signal);
    }
  }
  return {mountAll, close};
})();
