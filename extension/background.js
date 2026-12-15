// Only explicitly enabled services with granted site access may be collected.
importScripts('presence.js');
importScripts('sync_settings.js');
const {services, normalize, selected} = CredentialSync;
const HOST_NAME = 'unified_cred_sync';
let queue = Promise.resolve();

async function settings() {
  return normalize((await chrome.storage.local.get('syncSettings')).syncSettings);
}

async function outcome(ok, badge, detail, revision = '') {
  // Preferences and status only: never store session values in extension storage.
  const status = {ok, detail, revision, time: new Date().toISOString()};
  await chrome.storage.local.set({lastSync: status});
  await chrome.action.setBadgeText({text: badge});
  await chrome.action.setBadgeBackgroundColor({color: ok ? '#28664c' : '#a23c37'});
  await chrome.action.setTitle({title: `Credential Sync: ${detail}`});
  return status;
}

async function refreshState() {
  const current = await settings();
  const enabled = selected(current);
  await chrome.action.setBadgeText({text: enabled.length ? '' : 'OFF'});
  await chrome.action.setBadgeBackgroundColor({color: '#59636e'});
  await chrome.action.setTitle({title: enabled.length ? 'Credential Sync: Open preferences' : 'Credential Sync: Off — choose services to begin'});
}

function belongsTo(domain, base) {
  const value = (domain || '').replace(/^\./, '');
  return value === base || value.endsWith('.' + base);
}

async function collect(service) {
  if (service === 'roblox') {
    const cookie = await chrome.cookies.get({url: 'https://www.roblox.com', name: '.ROBLOSECURITY'});
    if (!cookie?.value) return null;
    const result = {roblox_cookie: cookie.value};
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    try {
      // The browser attaches its own Roblox cookies; Cookie is a forbidden fetch header.
      const response = await fetch('https://users.roblox.com/v1/users/authenticated', {
        credentials: 'include', signal: controller.signal,
      });
      if (response.ok) result.user_id = (await response.json()).id;
    } catch {
      // A temporary identity lookup failure must not erase the app's saved user ID.
    } finally {
      clearTimeout(timeout);
    }
    return result;
  }
  if (service === 'rolimons') {
    const result = {};
    for (const [name, field] of [['_RoliData', 'roli_data'], ['_RoliVerification', 'roli_verification']]) {
      const cookie = await chrome.cookies.get({url: 'https://www.rolimons.com', name});
      if (cookie?.value) result[field] = cookie.value;
    }
    return Object.keys(result).length ? result : null;
  }
  if (service === 'adurite') {
    const jar = await chrome.cookies.getAll({domain: 'adurite.com'});
    const cookies = Object.fromEntries(jar.filter(cookie => belongsTo(cookie.domain, 'adurite.com') && cookie.value)
      .map(cookie => [cookie.name, cookie.value]));
    return Object.keys(cookies).length ? {adurite_cookies: cookies} : null;
  }
  if (service === 'routility') {
    const jar = await chrome.cookies.getAll({url: 'https://routility.io/api/ads/'});
    const cookies = Object.fromEntries(jar.filter(cookie => cookie.httpOnly && cookie.secure &&
      cookie.domain.replace(/^\./, '') === 'routility.io' && !/^(?:cf_|__cf)/.test(cookie.name) && cookie.value)
      .map(cookie => [cookie.name, cookie.value]));
    // Empty is intentional: a logout clears only the saved RoUtility session.
    return {routility_cookies: cookies};
  }
  return null;
}

async function syncNow(reason, changedService = null) {
  let revision = '';
  const finish = (...args) => outcome(...args, revision);
  try {
    const current = await settings();
    revision = current.revision;
    const enabled = selected(current);
    if (!enabled.length) return finish(false, 'OFF', 'Sync is off. Choose services and save preferences.');
    if (reason === 'automatic' && !current.automatic) return {ok: false, skipped: true};
    const requested = changedService ? enabled.filter(key => key === changedService) : enabled;
    if (!requested.length) return {ok: false, skipped: true};
    const permitted = [];
    for (const key of requested) {
      if (await chrome.permissions.contains({origins: services[key].origins})) permitted.push(key);
    }
    if (permitted.length !== requested.length) {
      return finish(false, '!', 'Site access is missing. Open preferences and save to grant it.');
    }
    const payload = {};
    const captured = [];
    const missing = [];
    for (const key of permitted) {
      const values = await collect(key);
      if (values) {
        Object.assign(payload, values);
        captured.push(key);
      } else missing.push(services[key].name);
    }
    // Consent/site access may change while cookie reads or identity lookup await.
    const latest = await settings();
    if (JSON.stringify(latest) !== JSON.stringify(current)) {
      await refreshState();
      return {ok: false, skipped: true};
    }
    for (const key of permitted) {
      if (!await chrome.permissions.contains({origins: services[key].origins})) {
        return finish(false, '!', 'Site access changed. No credentials were sent.');
      }
    }
    if (!captured.length) return finish(false, '!', `No session found. Sign in to ${missing.join(', ')}.`);
    payload.services = captured;
    let reply;
    try {
      reply = await chrome.runtime.sendNativeMessage(HOST_NAME, payload);
    } catch {
      return finish(false, 'ERR', 'Local host unavailable. Follow the host setup steps.');
    }
    if (!reply?.ok) return finish(false, 'ERR', 'The local host rejected the update. Check the app setup.');
    if (reply.partial) return finish(false, '!', 'Some app files could not be updated. Check the apps and retry.');
    if (!reply.files) return finish(false, '!', 'No matching app files found. Open the related app once, then retry.');
    const names = captured.map(key => services[key].name).join(', ');
    return finish(true, 'OK', `Synced ${names}.${missing.length ? ` No session found for ${missing.join(', ')}.` : ''}`);
  } catch {
    return finish(false, 'ERR', 'Sync could not complete. Check site access and local app setup.');
  }
}

function enqueue(reason, service = null) {
  queue = queue.catch(() => {}).then(() => syncNow(reason, service));
  return queue;
}

chrome.runtime.onInstalled.addListener(async () => { await refreshState(); });
chrome.runtime.onStartup.addListener(() => enqueue('automatic'));
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'local' && changes.syncSettings) return refreshState();
});
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (sender.id !== chrome.runtime.id) return false;
  if (message?.action === 'syncNow') {
    enqueue('manual').then(sendResponse).catch(() => sendResponse({ok: false, detail: 'Sync could not complete.'}));
    return true;
  }
  if (message?.action === 'settingsChanged') {
    refreshState().then(() => sendResponse({ok: true})).catch(() => sendResponse({ok: false}));
    return true;
  }
  return false;
});
chrome.cookies.onChanged.addListener(change => {
  const cookie = change.cookie;
  if (!cookie) return;
  let service = null;
  if (belongsTo(cookie.domain, 'routility.io') && cookie.httpOnly && cookie.secure &&
      !/^(?:cf_|__cf)/.test(cookie.name) && change.cause !== 'overwrite') service = 'routility';
  else if (change.removed) return;
  else if (belongsTo(cookie.domain, 'roblox.com') && cookie.name === '.ROBLOSECURITY') service = 'roblox';
  else if (belongsTo(cookie.domain, 'rolimons.com') && ['_RoliData', '_RoliVerification'].includes(cookie.name)) service = 'rolimons';
  else if (belongsTo(cookie.domain, 'adurite.com')) service = 'adurite';
  if (service) return enqueue('automatic', service);
});
