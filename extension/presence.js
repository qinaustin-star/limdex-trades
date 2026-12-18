// Announce only this extension's presence. Never query the page or browser profile.
(() => {
  const alarm = 'limdex-presence';
  async function announce() {
    try {
      await fetch('http://127.0.0.1:5100/api/extensions/presence/credentials', {
        method: 'POST', body: 'limdex-presence-v1', credentials: 'omit',
        redirect: 'error', cache: 'no-store', referrerPolicy: 'no-referrer',
        signal: AbortSignal.timeout(3000),
      });
    } catch {
      // Market is optional. Never initiate a sync or prompt for access.
    }
  }

  function start() {
    chrome.alarms.create(alarm, {periodInMinutes: 1});
    return announce();
  }

  if (typeof document !== 'undefined') {
    // A popup may open long after browser startup or while the worker sleeps.
    // Report immediately, without postponing an existing repeating alarm.
    void announce();
    chrome.alarms.get(alarm).then(current => {
      if (current?.periodInMinutes !== 1) chrome.alarms.create(alarm, {periodInMinutes: 1});
    }).catch(() => {});
    return;
  }

  chrome.runtime.onInstalled.addListener(start);
  chrome.runtime.onStartup.addListener(start);
  chrome.alarms.onAlarm.addListener(event => {
    if (event.name === alarm) return announce();
  });
})();
