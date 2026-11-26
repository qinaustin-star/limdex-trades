// Unified App credential sync - MV3 service worker.
// Hands session cookies to a registered Native Messaging host, which merges
// them straight into the app's config.json. No polling, no HTTP push.
// NEVER touches opt_secret / roblox_cloud_api_key.

const ROBLOX_COOKIE_URL = "https://www.roblox.com";
const ROLIMONS_COOKIE_URL = "https://www.rolimons.com";
const ROUTILITY_COOKIE_URL = "https://routility.io/api/ads/";
const ADURITE_COOKIE_DOMAIN = "adurite.com";
const AUTH_URL = "https://users.roblox.com/v1/users/authenticated";
const HOST_NAME = "unified_cred_sync";

function setBadge(ok, text) {
  const color = ok ? "#2e7d52" : "#c0392b";
  chrome.action.setBadgeBackgroundColor({ color });
  chrome.action.setBadgeText({ text });
}

function recordOutcome(ok, text, detail, title) {
  const entry = { ok, text, detail: detail || "", time: new Date().toISOString() };
  chrome.storage.local.set({ lastSync: entry });
  chrome.action.setTitle({ title });
}

async function collectCredentials() {
  const cookie = await chrome.cookies.get({ url: ROBLOX_COOKIE_URL, name: ".ROBLOSECURITY" });
  if (!cookie || !cookie.value) {
    console.log("[sync] no .ROBLOSECURITY cookie - not logged in?");
    return null;
  }
  let userId = null;
  try {
    const auth = await fetch(AUTH_URL, {
      headers: { "Cookie": `.ROBLOSECURITY=${cookie.value}` },
    });
    if (auth.ok) {
      userId = (await auth.json()).id;
    } else {
      console.log(`[sync] auth check failed: ${auth.status}`);
    }
  } catch (e) {
    console.log(`[sync] auth check error: ${e}`);
  }
  const roliData = await chrome.cookies.get({ url: ROLIMONS_COOKIE_URL, name: "_RoliData" });
  const roliVerify = await chrome.cookies.get({ url: ROLIMONS_COOKIE_URL, name: "_RoliVerification" });
  // Whole adurite.com jar (cf_clearance etc. rotate; host merges non-empty values).
  let aduriteCookies = {};
  try {
    const jar = await chrome.cookies.getAll({ domain: ADURITE_COOKIE_DOMAIN });
    for (const c of jar || []) {
      if (c.value) aduriteCookies[c.name] = c.value;
    }
  } catch (e) {
    console.log(`[sync] adurite cookie read failed: ${e}`);
  }
  let routilityCookies;
  try {
    const jar = await chrome.cookies.getAll({ url: ROUTILITY_COOKIE_URL });
    routilityCookies = Object.fromEntries(jar
      .filter(c => c.httpOnly && c.secure && c.domain.replace(/^\./, "") === "routility.io"
        && !/^(?:cf_|__cf)/.test(c.name) && c.value)
      .map(c => [c.name, c.value]));
  } catch {
    console.log("[sync] RoUtility cookie read failed");
  }
  return {
    roblox_cookie: cookie.value,
    user_id: userId,
    roli_data: roliData ? roliData.value : "",
    roli_verification: roliVerify ? roliVerify.value : "",
    adurite_cookies: aduriteCookies,
    routility_cookies: routilityCookies,
  };
}

async function syncNow(reason) {
  try {
    const creds = await collectCredentials();
    if (!creds) {
      setBadge(false, "!");
      recordOutcome(false, "!", "No .ROBLOSECURITY cookie - log into roblox.com in this browser.",
        "Credential Sync: Sign in to Roblox");
      return;
    }
    // sendNativeMessage starts the registered host per call and closes it after the reply.
    const reply = await chrome.runtime.sendNativeMessage(HOST_NAME, creds);
    if (reply && reply.ok) {
      setBadge(true, "OK");
      recordOutcome(true, "OK", `reason=${reason}; updated: ${(reply.updated || []).join(", ") || "nothing changed"}`,
        reply.updated?.length ? "Credentials synced" : "Credentials up to date");
      console.log(`[sync] pushed via native host (${reason}), updated: ${(reply.updated || []).join(", ") || "nothing changed"}`);
    } else {
      setBadge(false, "ERR");
      recordOutcome(false, "ERR", "Sync failed: native host rejected the update.",
        "Credential Sync: Host rejected update");
      console.log(`[sync] host rejected sync (${reason}): ${JSON.stringify(reply)}`);
    }
  } catch (e) {
    const diag = `err=${e} | extId=${chrome.runtime.id} | mv=${chrome.runtime.getManifest().version} | ${navigator.userAgent}`;
    setBadge(false, "ERR");
    recordOutcome(false, "ERR", "Sync failed: native host unreachable.",
      "Credential Sync: Host unavailable");
    console.log(`[sync] DIAG ${diag}`);
  }
}

chrome.runtime.onInstalled.addListener(() => syncNow("installed"));
chrome.runtime.onStartup.addListener(() => syncNow("startup"));
chrome.action.onClicked.addListener(() => syncNow("manual-click"));
chrome.cookies.onChanged.addListener((change) => {
  if (change.cookie.domain.replace(/^\./, "") === "routility.io" &&
      change.cookie.httpOnly && change.cookie.secure &&
      !/^(?:cf_|__cf)/.test(change.cookie.name) && change.cause !== "overwrite") {
    return syncNow("routility-session-change");
  }
  // Logout/rotation fires a removal first; racing it would push the dead
  // cookie over the good one, so removals are never synced.
  if (change.removed) return;
  const domain=(change.cookie.domain||"").replace(/^\./,"");
  if (change.cookie.name === ".ROBLOSECURITY") return syncNow("cookie-change");
  else if (["_RoliData","_RoliVerification"].includes(change.cookie.name) &&
           (domain === "rolimons.com" || domain.endsWith(".rolimons.com"))) {
    return syncNow("rolimons-cookie-change");
  }
  else if (change.cookie.domain && change.cookie.domain.endsWith(ADURITE_COOKIE_DOMAIN)) {
    return syncNow("adurite-cookie-change");
  }
});
