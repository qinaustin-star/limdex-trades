(function(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.ItemBadges = api;
})(typeof window === "undefined" ? globalThis : window, function() {
  const labels = {projected:"Projected", hyped:"Hyped", hoarded:"Hoarded",
    rare:"Rare", "ultra-rare":"Ultra-rare"};
  const order = ["projected", "hyped", "hoarded", "rare", "ultra-rare"];
  function render(keys) {
    const found = new Set(Array.isArray(keys) ? keys.filter(key => Object.hasOwn(labels, key)) : []);
    if (found.has("ultra-rare")) found.delete("rare");
    return order.filter(key => found.has(key)).map(key =>
      `<span class="item-badge" role="img" aria-label="${labels[key]}" data-badge="${key}"><img src="/static/item-badges/${key}.png" alt=""></span>`
    ).join("");
  }
  return {render};
});
