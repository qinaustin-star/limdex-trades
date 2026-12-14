/* Sender settings. Import and clear act immediately. Limits use Save changes. */
function mountRecipientMetrics(sender, filters) {
  const panel = document.createElement("fieldset");
  panel.className = "recipient-metrics";
  panel.innerHTML = `
    <legend>Recipient filters</legend>
    <div class="metric-grid"></div>
    <label class="metric-toggle">
      <input type="checkbox" data-path="filters.include_unknown_recipients" data-kind="bool">
      Allow missing data
    </label>
    <div class="metric-source">
      <div class="metric-status" role="status">Checking CSV…</div>
      <div class="metric-actions">
        <button type="button" class="metric-help" aria-label="Recipient filter help" aria-expanded="false" aria-controls="metricGuide">?</button>
        <input type="file" accept=".csv,text/csv" aria-label="Recipient CSV" hidden>
        <button type="button" class="btn btn-ghost" data-import>Import CSV</button>
        <button type="button" class="btn btn-ghost" data-clear>Clear data</button>
      </div>
    </div>
    <div id="metricGuide" hidden>
      <p>Both limits count. Leave a field blank for no limit. Allow missing data includes unlisted users and skips unknown values.</p>
      <p>Import and clear apply immediately. The local CSV stays unchanged until you replace it. Use UTF-8, up to 2 MiB and 50,000 rows.</p>
      <code>user_id,inventory_value,trade_ads<br>101,45000,12<br>102,72000,</code>
    </div>`;
  const grid = panel.querySelector(".metric-grid");
  for (const [key, name] of [["inventory_value", "inventory value"], ["trade_ads", "trade ads"]]) {
    for (const side of ["min", "max"]) {
      const field = side + "_" + key;
      const label = document.createElement("label");
      label.textContent = (side === "min" ? "Min " : "Max ") + name;
      const input = document.createElement("input");
      input.type = "text";
      input.inputMode = "numeric";
      input.placeholder = "No limit";
      input.dataset.path = "filters." + field;
      input.dataset.kind = "recipient-limit";
      input.value = filters[field] ?? "";
      label.append(input);
      grid.append(label);
    }
  }
  panel.querySelector('input[type="checkbox"]').checked = filters.include_unknown_recipients === true;
  sender.append(panel);
  const status = panel.querySelector(".metric-status");
  const file = panel.querySelector('input[type="file"]');
  const choose = panel.querySelector("[data-import]");
  const clear = panel.querySelector("[data-clear]");
  const help = panel.querySelector(".metric-help");
  const guide = panel.querySelector("#metricGuide");
  help.onclick = () => {
    guide.hidden = !guide.hidden;
    help.setAttribute("aria-expanded", String(!guide.hidden));
  };
  let present = true;
  async function update(method, body) {
    choose.disabled = clear.disabled = true;
    try {
      const response = await fetch("/api/recipient-metrics", {
        method, body, headers: body ? {"Content-Type": "text/csv"} : {}, cache: "no-store"
      });
      const result = await response.json();
      if (!response.ok) {
        status.textContent = result.error || "Could not update recipient data.";
        return;
      }
      present = result.count > 0;
      status.textContent = present
        ? `${result.count} users / ${result.inventory_value} values / ${result.trade_ads} ad counts`
        : "No CSV loaded";
    } catch {
      status.textContent = "Recipient data unavailable. Try again.";
    } finally {
      choose.disabled = false;
      clear.disabled = !present;
    }
  }
  choose.onclick = () => file.click();
  file.onchange = async () => {
    const selected = file.files[0];
    file.value = "";
    if (!selected) return;
    if (selected.size > 2 * 1024 * 1024) {
      status.textContent = "Choose a CSV of at most 2 MiB.";
      return;
    }
    if (present && !await askOk("Replace the local recipient data now?", "Replace")) return;
    await update("POST", selected);
  };
  clear.onclick = async () => {
    if (await askOk("Clear the local CSV now? Saved limits will still require data.", "Clear data")) {
      await update("DELETE");
    }
  };
  sender.addEventListener("toggle", () => {
    if (sender.open && !choose.disabled) update("GET");
  });
}
