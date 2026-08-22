// Unified App credential sync - MV3 service worker.
// Hands session cookies to a registered Native Messaging host, which merges
// them straight into the app's config.json. No polling, no HTTP push.
// NEVER touches opt_secret / roblox_cloud_api_key.

const ROBLOX_COOKIE_URL = "https://www.roblox.com";
const ROLIMONS_COOKIE_URL = "https://www.rolimons.com";
const AUTH_URL = "https://users.roblox.com/v1/users/authenticated";
const HOST_NAME = "unified_cred_sync";

function setBadge(ok, text) {
  const color = ok ? "#2e7d52" : "#c0392b";
  chrome.action.setBadgeBackgroundColor({ color });
  chrome.action.setBadgeText({ text });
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
  return {
    roblox_cookie: cookie.value,
    user_id: userId,
    roli_data: roliData ? roliData.value : "",
    roli_verification: roliVerify ? roliVerify.value : "",
  };
}

async function syncNow(reason) {
  try {
    const creds = await collectCredentials();
    if (!creds) {
      setBadge(false, "!");
      return;
    }
    // sendNativeMessage starts the registered host per call and closes it after the reply.
    const reply = await chrome.runtime.sendNativeMessage(HOST_NAME, creds);
    if (reply && reply.ok) {
      setBadge(true, "OK");
      console.log(`[sync] pushed via native host (${reason}), updated: ${(reply.updated || []).join(", ") || "nothing changed"}`);
    } else {
      setBadge(false, "ERR");
      console.log(`[sync] host rejected sync (${reason}): ${JSON.stringify(reply)}`);
    }
  } catch (e) {
    setBadge(false, "ERR");
    console.log(`[sync] native host unreachable (${reason}) - ran install_host.bat? error: ${e}`);
  }
}

chrome.runtime.onInstalled.addListener(() => syncNow("installed"));
chrome.runtime.onStartup.addListener(() => syncNow("startup"));
chrome.cookies.onChanged.addListener((change) => {
  if (change.cookie.name === ".ROBLOSECURITY") syncNow("cookie-change");
});
