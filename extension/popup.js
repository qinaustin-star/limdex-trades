'use strict';
const {services: providerSettings, normalize: normalizeSettings, selected: selectedServices} = CredentialSync;
const form = document.getElementById('preferences');
const saveButton = document.getElementById('save');
const syncButton = document.getElementById('sync');
const statusText = document.getElementById('status');
let saved = normalizeSettings(null);
let dirty = false;
let busy = false;

function buttons() {
  saveButton.disabled = busy;
  syncButton.disabled = busy || dirty || !selectedServices(saved).length;
}
function displayStatus(lastSync) {
  if (!selectedServices(saved).length) statusText.textContent = 'Sync is off. Choose services, then save preferences.';
  else if (lastSync?.revision === saved.revision) statusText.textContent = lastSync.detail;
  else statusText.textContent = saved.automatic ? 'Ready. Automatic sync is enabled.' : 'Ready. Select Sync now when you want to copy sessions.';
  const time = lastSync?.revision === saved.revision && lastSync.time ? new Date(lastSync.time) : null;
  document.getElementById('last-sync').textContent = time && !Number.isNaN(time.getTime()) ? `Last attempt: ${time.toLocaleString()}` : '';
}
function showPreferences(value) {
  saved = normalizeSettings(value);
  for (const key of Object.keys(providerSettings)) document.getElementById(key).checked = saved.services[key];
  document.getElementById('automatic').checked = saved.automatic;
  dirty = false;
  buttons();
}

form.addEventListener('change', () => {
  dirty = true;
  statusText.textContent = 'Unsaved changes. Save preferences before syncing.';
  buttons();
});
form.addEventListener('submit', async event => {
  event.preventDefault();
  if (busy) return;
  const chosen = Object.keys(providerSettings).filter(key => document.getElementById(key).checked);
  const origins = chosen.flatMap(key => providerSettings[key].origins);
  busy = true;
  buttons();
  try {
    // Call directly from the user gesture, before other async work.
    if (origins.length && !await chrome.permissions.request({origins})) {
      statusText.textContent = 'Site access was not granted. Saved preferences are unchanged.';
      return;
    }
    const value = {
      version: 1, revision: crypto.randomUUID(),
      automatic: chosen.length > 0 && document.getElementById('automatic').checked,
      services: Object.fromEntries(Object.keys(providerSettings).map(key => [key, chosen.includes(key)])),
    };
    await chrome.storage.local.set({syncSettings: value, lastSync: null});
    showPreferences(value);
    const remove = Object.keys(providerSettings).filter(key => !chosen.includes(key)).flatMap(key => providerSettings[key].origins);
    if (remove.length) await chrome.permissions.remove({origins: remove});
    await chrome.runtime.sendMessage({action: 'settingsChanged'});
    displayStatus(null);
    if (chosen.length) statusText.textContent = 'Preferences saved. Select Sync now to copy sessions immediately.';
  } catch {
    statusText.textContent = 'Setup could not complete. Reopen preferences to check the saved choices and site access.';
  } finally {
    busy = false;
    buttons();
  }
});
syncButton.addEventListener('click', async () => {
  if (busy || dirty || !selectedServices(saved).length) return;
  busy = true;
  buttons();
  statusText.textContent = 'Syncing selected services…';
  try {
    const reply = await chrome.runtime.sendMessage({action: 'syncNow'});
    statusText.textContent = reply?.detail || 'Preferences changed. Check the saved choices and try again.';
    const data = await chrome.storage.local.get(['syncSettings', 'lastSync']);
    showPreferences(data.syncSettings);
    displayStatus(data.lastSync);
  } catch {
    statusText.textContent = 'Sync unavailable. Reload the extension and check the local host setup.';
  } finally {
    busy = false;
    buttons();
  }
});
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'local' && changes.lastSync && !dirty && !busy) displayStatus(changes.lastSync.newValue);
});
(async () => {
  try {
    const data = await chrome.storage.local.get(['syncSettings', 'lastSync']);
    showPreferences(data.syncSettings);
    displayStatus(data.lastSync);
  } catch {
    saveButton.disabled = true;
    statusText.textContent = 'Preferences could not be loaded. Reload the extension to retry.';
  }
})();
