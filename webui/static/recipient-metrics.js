/* Recipient profile lookups run only during preparation with active limits. */
function mountRecipientMetrics(sender, filters) {
  const panel = document.createElement("fieldset");
  panel.className = "recipient-metrics";
  panel.innerHTML = `
    <legend>Recipient filters</legend>
    <div class="metric-grid"></div>
    <div class="metric-options">
      <label class="metric-toggle">
        <input type="checkbox" data-path="filters.include_unknown_recipients" data-kind="bool">
        Allow missing data
      </label>
      <button type="button" class="metric-help" aria-label="Recipient filter help" aria-expanded="false" aria-controls="metricGuide">?</button>
    </div>
    <div id="metricGuide" hidden>
      <p>Prepare checks Rolimon’s value and total trade ads automatically. Results are cached for 30 minutes.</p>
      <p>Limits are inclusive. Blank means no limit. Allow missing data skips unknown fields while checking known values.</p>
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
  const help = panel.querySelector(".metric-help");
  const guide = panel.querySelector("#metricGuide");
  help.onclick = () => {
    guide.hidden = !guide.hidden;
    help.setAttribute("aria-expanded", String(!guide.hidden));
  };
}
