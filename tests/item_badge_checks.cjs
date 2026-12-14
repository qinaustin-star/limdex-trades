const assert = require('node:assert/strict');
const B = require('../webui/static/item-badges.js');

const html = B.render(['rare', 'projected', 'hyped', 'projected', 'hoarded', 'ultra-rare']);
assert.equal((html.match(/data-badge=/g) || []).length, 4);
assert(!html.includes('data-badge="rare"'));
assert(html.includes('aria-label="Ultra Rare: One of the rarest limiteds, very few copies exist."'));
assert(!B.render(['<img src=x onerror=alert(1)>']).includes('<img'));
assert.equal(B.render([]), '');
assert(html.includes('title="Projected\nThe RAP looks inflated, so treat it with care."') && !html.includes('Rolimons') && !html.includes('Routility'));
assert(html.includes('/static/item-badges/projected.png'));
assert(html.includes('alt=""'));
assert(html.indexOf('projected') < html.indexOf('hyped'));
assert(html.indexOf('hyped') < html.indexOf('hoarded'));
assert(html.indexOf('hoarded') < html.indexOf('ultra-rare'));
