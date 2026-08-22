// Unified App credential sync - MV3 service worker.
// Reads session cookies from logged-in Roblox/Rolimons tabs and pushes them to
// the local Unified App. NEVER touches opt_secret / roblox_cloud_api_key.

const ROBLOX_COOKIE_URL = "https://www.roblox.com";
const ROLIMONS_COOKIE_URL = "https://www.rolimons.com";
const AUTH_URL = "https://users.roblox.com/v1/users/authenticated";
const PORT_START = 5000;
const PORT_END = 5020;

function setBadge(ok, text) {
  const color = ok ? "#2e7d52" : "#c0392b";
  chrome.action.setBadgeBackgroundColor({ color });
  chrome.action.setBadgeText({ text });
}

async function getAppBase() {
  for (let port = PORT_START; port <= PORT_END; port++) {
    const base = `http://127.0.0.1:${port}`;
    try {
      const r = await fetch(`${base}/api/ping`, { signal: AbortSignal.timeout(1500) });
      if (r.ok) {
        const data = await r.json();
        if (data && data.ok) return base;
      }
    } catch (e) { /* port closed - keep scanning */ }
  }
  return null;
}

async function collectCredentials() {
  const cookie = await chrome.cookies.get({ url: ROBLOX_COOKIE_URL, name: ".ROBLOSECURITY" });
  if (!cookie || !cookie.value) {
    console.log("[sync] no .ROBLOSECURITY cookie - not logged in?");
    return null;
  }
  const auth = await fetch(AUTH_URL, {
    headers: { "Cookie": `.ROBLOSECURITY=${cookie.value}` },
  });
  if (!auth.ok) {
    console.log(`[sync] auth check failed: ${auth.status}`);
    return null;
  }
  const authData = await auth.json();
  const roliData = await chrome.cookies.get({ url: ROLIMONS_COOKIE_URL, name: "_RoliData" });
  const roliVerify = await chrome.cookies.get({ url: ROLIMONS_COOKIE_URL, name: "_RoliVerification" });
  return {
    roblox_cookie: cookie.value,
    user_id: authData.id,
    roli_data: roliData ? roliData.value : "",
    roli_verification: roliVerify ? roliVerify.value : "",
  };
}

async function syncNow() {
  try {
    const base = await getAppBase();
    if (!base) {
      setBadge(false, "?");
      console.log("[sync] Unified App not found on ports 5000-5020");
      return;
    }
    const creds = await collectCredentials();
    if (!creds) {
      setBadge(false, "!");
      return;
    }
    const r = await fetch(`${base}/api/credentials-sync`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(creds),
    });
    if (r.ok) {
      const data = await r.json();
      setBadge(true, "OK");
      console.log(`[sync] pushed, updated: ${(data.updated || []).join(", ") || "nothing changed"}`);
    } else {
      setBadge(false, "ERR");
      console.log(`[sync] app rejected sync: ${r.status}`);
    }
  } catch (e) {
    setBadge(false, "ERR");
    console.log(`[sync] error: ${e}`);
  }
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.alarms.create("cred-sync", { periodInMinutes: 15 });
  syncNow();
});
chrome.runtime.onStartup.addListener(() => {
  chrome.alarms.create("cred-sync", { periodInMinutes: 15 });
  syncNow();
});
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "cred-sync") syncNow();
});
chrome.cookies.onChanged.addListener((change) => {
  if (change.cookie.name === ".ROBLOSECURITY") syncNow();
});
