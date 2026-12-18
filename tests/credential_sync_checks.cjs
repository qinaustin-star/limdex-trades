'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const extension = path.join(__dirname, '../extension');
const plain = value => JSON.parse(JSON.stringify(value));

function preferences(keys, automatic = false, revision = 'saved-choice') {
  return {version: 1, revision, automatic, services: Object.fromEntries(keys.map(key => [key, true]))};
}
function harness(options = {}) {
  const state = {syncSettings: options.preferences};
  const reads = [], messages = [], requests = [], badges = [], titles = [], writes = [], logs = [];
  const events = {};
  let grants = options.grants !== false;
  const event = key => ({addListener(fn) {events[key] = fn;}});
  let context;
  const chrome = {
    alarms: {create() {}, onAlarm: event('alarm')},
    action: {setBadgeText({text}) {badges.push(text);}, setBadgeBackgroundColor() {}, setTitle({title}) {titles.push(title);}},
    permissions: {contains: async () => grants},
    storage: {
      local: {
        get: async () => plain(state),
        set: async value => {
          const changes = Object.fromEntries(Object.entries(plain(value)).map(([key, newValue]) => [key, {newValue}]));
          Object.assign(state, plain(value)); writes.push(plain(value));
          if (events.storage) await events.storage(changes, 'local');
        },
      },
      onChanged: event('storage'),
    },
    cookies: {
      get: async args => {
        reads.push(plain(args));
        if (options.cookie) return options.cookie(args, reads.length);
        return {value: `SECRET-${args.name}`};
      },
      getAll: async args => {
        reads.push(plain(args));
        if (options.jar) return options.jar(args);
        return args.domain ? [
          {domain: '.adurite.com', name: 'session', value: 'SECRET-ADURITE'},
          {domain: 'notadurite.com', name: 'wrong', value: 'SECRET-WRONG'},
        ] : [
          {domain: '.routility.io', httpOnly: true, secure: true, name: 'session', value: 'SECRET-ROUTILITY'},
          {domain: '.routility.io', httpOnly: true, secure: true, name: 'cf_clearance', value: 'SECRET-CF'},
          {domain: '.routility.io', httpOnly: false, secure: true, name: 'public', value: 'SECRET-PUBLIC'},
        ];
      },
      onChanged: event('cookie'),
    },
    runtime: {
      id: 'owned-extension', onInstalled: event('install'), onStartup: event('startup'), onMessage: event('message'),
      sendNativeMessage: async (host, payload) => {
        messages.push({host, payload: plain(payload)});
        if (options.host) return options.host(payload);
        return {ok: true, updated: ['fixture'], files: 1};
      },
    },
  };
  context = vm.createContext({chrome, AbortSignal, AbortController, setTimeout, clearTimeout,
    console: {log: (...args) => logs.push(args.join(' '))},
    fetch: async (url, args) => {requests.push({url, args}); return {ok: true, json: async () => ({id: 1001})};},
    importScripts: name => vm.runInContext(fs.readFileSync(path.join(extension, name), 'utf8'), context),
  });
  vm.runInContext(fs.readFileSync(path.join(extension, 'background.js'), 'utf8'), context);
  return {state, reads, messages, requests, badges, titles, writes, logs, events, chrome,
    allow(value) {grants = value;},
    run: (reason = 'manual') => vm.runInContext(`syncNow(${JSON.stringify(reason)})`, context),
    enqueue: () => vm.runInContext("enqueue('manual')", context),
  };
}

test('the local connection signal never activates sync or sends browser data', async () => {
  const h = harness();
  await h.events.alarm({name: 'unrelated'});
  assert.equal(h.requests.length, 0);
  await h.events.alarm({name: 'limdex-presence'});
  assert.equal(h.requests.length, 1);
  const {url, args} = h.requests[0];
  assert.equal(url, 'http://127.0.0.1:5100/api/extensions/presence/credentials');
  assert.deepEqual(plain({...args, signal: undefined}), {
    method: 'POST', body: 'limdex-presence-v1', credentials: 'omit',
    redirect: 'error', cache: 'no-store', referrerPolicy: 'no-referrer',
  });
  assert.equal(h.reads.length + h.messages.length + h.writes.length, 0);
});

test('popup presence repairs a missing alarm without delaying a scheduled signal', async () => {
  for (const current of [undefined, {periodInMinutes: 1}]) {
    const alarms = [], requests = [];
    const chrome = {alarms: {
      get: async name => { assert.equal(name, 'limdex-presence'); return current; },
      create: (name, options) => alarms.push([name, options.periodInMinutes]),
    }};
    vm.runInNewContext(fs.readFileSync(path.join(extension, 'presence.js'), 'utf8'), {
      document: {}, chrome, AbortSignal, fetch: async (url, args) => requests.push([url, args]),
    });
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(alarms, current ? [] : [['limdex-presence', 1]]);
    assert.equal(requests.length, 1);
    assert.equal(requests[0][0], 'http://127.0.0.1:5100/api/extensions/presence/credentials');
    assert.equal(requests[0][1].credentials, 'omit');
    assert.equal(requests[0][1].body, 'limdex-presence-v1');
  }
});

test('new installs, startup, cookie events and manual requests read nothing before opt-in', async () => {
  const h = harness();
  await h.events.install({reason: 'install'});
  await h.events.startup();
  await h.events.cookie({removed: false, cookie: {domain: '.roblox.com', name: '.ROBLOSECURITY'}});
  await h.run();
  assert.equal(h.reads.length, 0); assert.equal(h.messages.length, 0); assert.equal(h.requests.length, 0);
  assert.equal(h.badges.at(-1), 'OFF');
});

test('old, unknown or incomplete preference records default off', async () => {
  for (const value of [{services: {roblox: true}}, {version: 99, revision: 'old', services: {roblox: true}},
    {version: 1, automatic: true, services: {roblox: true}}]) {
    const h = harness({preferences: value}); await h.run();
    assert.equal(h.reads.length, 0); assert.equal(h.messages.length, 0);
  }
});

test('saving preferences and extension updates never copy sessions', async () => {
  const h = harness();
  await h.chrome.storage.local.set({syncSettings: preferences(['roblox'], true)});
  await h.events.install({reason: 'update'});
  assert.equal(h.reads.length, 0); assert.equal(h.messages.length, 0);
});

test('Roblox-only sync reads no other provider and uses browser-managed authentication', async () => {
  const h = harness({preferences: preferences(['roblox'])}); await h.run();
  assert.equal(h.reads.length, 1); assert.equal(h.reads[0].name, '.ROBLOSECURITY');
  assert.deepEqual(Object.keys(h.messages[0].payload).sort(), ['roblox_cookie', 'services', 'user_id']);
  assert.deepEqual(h.messages[0].payload.services, ['roblox']);
  assert.equal(h.requests[0].args.credentials, 'include');
  assert.equal(h.requests[0].args.headers, undefined);
});

for (const key of ['rolimons', 'routility', 'adurite']) {
  test(`${key} works independently without a Roblox login or request`, async () => {
    const h = harness({preferences: preferences([key])}); await h.run();
    assert.equal(h.messages.length, 1); assert.equal(h.requests.length, 0);
    assert(h.reads.every(row => row.name !== '.ROBLOSECURITY'));
    const payload = h.messages[0].payload;
    assert.deepEqual(payload.services, [key]);
    assert.equal(Object.hasOwn(payload, 'roblox_cookie'), false);
    if (key === 'adurite') assert.deepEqual(payload.adurite_cookies, {session: 'SECRET-ADURITE'});
    if (key === 'routility') assert.deepEqual(payload.routility_cookies, {session: 'SECRET-ROUTILITY'});
  });
}

test('missing site permission prevents cookie reads and native messaging', async () => {
  const h = harness({preferences: preferences(['roblox']), grants: false}); await h.run();
  assert.equal(h.reads.length, 0); assert.equal(h.messages.length, 0); assert.equal(h.requests.length, 0);
  assert.match(h.state.lastSync.detail, /access is missing/);
});

test('automatic sync is independent of manual sync and starts disabled', async () => {
  const h = harness({preferences: preferences(['rolimons'])});
  await h.events.startup();
  await h.events.cookie({removed: false, cookie: {name: '_RoliData', domain: '.rolimons.com'}});
  assert.equal(h.reads.length, 0);
  await h.run(); assert.equal(h.messages.length, 1);
});

test('an automatic rotation reads only that enabled service', async () => {
  const h = harness({preferences: preferences(['roblox', 'rolimons', 'adurite'], true)});
  await h.events.cookie({removed: false, cookie: {name: '_RoliVerification', domain: '.rolimons.com'}});
  assert.equal(h.reads.length, 2); assert.equal(h.requests.length, 0);
  assert.deepEqual(h.messages[0].payload.services, ['rolimons']);
  await h.events.cookie({removed: false, cookie: {name: 'session', domain: '.routility.io', secure: true, httpOnly: true}});
  assert.equal(h.messages.length, 1);
});

test('lookalike domains and removed Roblox/Rolimons cookies cannot trigger sync', async () => {
  const h = harness({preferences: preferences(['roblox', 'rolimons', 'adurite'], true)});
  for (const [domain, name, removed] of [['notadurite.com', 'session', false], ['notroblox.com', '.ROBLOSECURITY', false],
    ['notrolimons.com', '_RoliData', false], ['.roblox.com', '.ROBLOSECURITY', true], ['.rolimons.com', '_RoliData', true]]) {
    await h.events.cookie({removed, cookie: {domain, name}});
  }
  assert.equal(h.reads.length, 0); assert.equal(h.messages.length, 0);
});

test('RoUtility logout sends only an intentional empty RoUtility session', async () => {
  const h = harness({preferences: preferences(['routility'], true), jar: () => []});
  await h.events.cookie({removed: true, cause: 'expired', cookie: {domain: '.routility.io', name: 'session', secure: true, httpOnly: true}});
  assert.deepEqual(h.messages[0].payload, {routility_cookies: {}, services: ['routility']});
});

test('turning a service off during collection cancels the outgoing payload', async () => {
  let release;
  const blocked = new Promise(resolve => {release = resolve;});
  const h = harness({preferences: preferences(['rolimons']), cookie: () => blocked});
  const pending = h.run();
  await new Promise(resolve => setImmediate(resolve));
  h.state.syncSettings = preferences([], false, 'turned-off');
  release({value: 'SECRET-PENDING'}); await pending;
  assert.equal(h.messages.length, 0); assert.equal(h.badges.at(-1), 'OFF');
});

test('revoking site permission during collection cancels native messaging', async () => {
  let h;
  h = harness({preferences: preferences(['rolimons']), cookie: () => {h.allow(false); return {value: 'SECRET-REVOKED'};}});
  await h.run(); assert.equal(h.messages.length, 0);
  assert.match(h.state.lastSync.detail, /No credentials were sent/);
});

test('session values and host diagnostics never enter storage, logs, or tooltips', async () => {
  for (const host of [() => ({ok: true, files: 1}), () => ({ok: false, error: 'SECRET-HOST'}),
    () => {throw Error('SECRET-TRANSPORT');}]) {
    const h = harness({preferences: preferences(['roblox', 'rolimons']), host}); await h.run();
    assert(!JSON.stringify({writes: h.writes, logs: h.logs, titles: h.titles}).includes('SECRET-'));
    assert.equal(h.state.lastSync.revision, 'saved-choice');
  }
});

test('missing sessions and missing app files are reported without false success', async () => {
  const missing = harness({preferences: preferences(['roblox']), cookie: () => null}); await missing.run();
  assert.equal(missing.messages.length, 0); assert.equal(missing.requests.length, 0);
  assert.match(missing.state.lastSync.detail, /No session found/);
  const noApp = harness({preferences: preferences(['adurite']), host: () => ({ok: true, files: 0})}); await noApp.run();
  assert.equal(noApp.state.lastSync.ok, false); assert.match(noApp.state.lastSync.detail, /No matching app/);
});

test('partial local writes are reported as needing attention', async () => {
  const h = harness({preferences: preferences(['roblox']), host: () => ({ok: true, files: 1, partial: true})});
  await h.run();
  assert.equal(h.state.lastSync.ok, false);
  assert.match(h.state.lastSync.detail, /Some app files could not be updated/);
});

test('queued syncs collect and send in order', async () => {
  let release;
  const first = new Promise(resolve => {release = resolve;});
  const h = harness({preferences: preferences(['roblox']), cookie: (_args, count) => count === 1 ? first : {value: 'SECOND'}});
  const one = h.enqueue(), two = h.enqueue();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.reads.length, 1);
  release({value: 'FIRST'}); await Promise.all([one, two]);
  assert.deepEqual(h.messages.map(row => row.payload.roblox_cookie), ['FIRST', 'SECOND']);
});

test('runtime sync commands are accepted only from the extension itself', async () => {
  const h = harness({preferences: preferences(['roblox'])});
  assert.equal(h.events.message({action: 'syncNow'}, {id: 'another-extension'}, () => {}), false);
  assert.equal(h.reads.length, 0);
  const reply = await new Promise(resolve => h.events.message({action: 'syncNow'}, {id: 'owned-extension'}, resolve));
  assert.equal(reply.ok, true); assert.equal(h.messages.length, 1);
});
