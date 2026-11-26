(function(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.ItemBadges = api;
})(typeof window === "undefined" ? globalThis : window, function() {
  const labels = {
    projected:["Projected","The RAP looks inflated, so treat it with care."],
    hyped:["Hyped","Lots of attention right now, so the price can swing."],
    hoarded:["Hoarded","A few owners hold most of the copies, so the price can swing."],
    rare:["Rare","Very few copies exist."],
    "ultra-rare":["Ultra Rare","One of the rarest limiteds, very few copies exist."]
  };
  const order = ["projected", "hyped", "hoarded", "rare", "ultra-rare"];
  function render(keys) {
    const found = new Set(Array.isArray(keys) ? keys.filter(key => Object.hasOwn(labels, key)) : []);
    if (found.has("ultra-rare")) found.delete("rare");
    return order.filter(key => found.has(key)).map(key =>
      `<span class="item-badge" role="img" aria-label="${labels[key][0]}: ${labels[key][1]}" title="${labels[key][0]}\n${labels[key][1]}" data-badge="${key}"><img src="/static/item-badges/${key}.png" alt=""></span>`
    ).join("");
  }
  return {render};
});
