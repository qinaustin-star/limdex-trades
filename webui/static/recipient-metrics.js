/* Sender settings. Import and clear act immediately. Limits use Save changes. */
function mountRecipientMetrics(sender, filters) {
  const panel = document.createElement("fieldset");
  panel.className = "recipient-metrics";
  panel.innerHTML = `
    <legend>Recipient filters</legend>
    <p>Use your own CSV. Values and ad counts stay local and do not refresh automatically.</p>
    <div class="metric-grid"></div>
    <label class="metric-toggle">
      <input type="checkbox" data-path="filters.include_unknown_recipients" data-kind="bool">
      Allow missing data, including users outside the CSV
    </label>
    <p>Limits include both endpoints. Leave a limit blank to turn it off. Save changes to apply limits.</p>
    <div class="metric-source">
      <strong>Local recipient data</strong>
      <div class="metric-status" role="status">Checking data...</div>
      <div class="metric-actions">
        <input type="file" accept=".csv,text/csv" aria-label="Recipient CSV" hidden>
        <button type="button" class="btn btn-ghost" data-import>Import CSV</button>
        <button type="button" class="btn btn-ghost" data-clear>Clear data</button>
      </div>
      <p>Import and clear take effect immediately. UTF-8 CSV up to 2 MiB, 50,000 rows.</p>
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
        : "No CSV loaded. Import data before running with limits.";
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
