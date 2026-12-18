# Limdex Credential Sync (Chrome extension)

Optional session sync for the desktop apps. Every service starts **off**,
including when upgrading from a version without preferences. The catalog-filter
extension is separate.

## Check the connection

In Market, select the puzzle piece beside Settings. **Connected** means Chrome
has reported this extension recently. It does not confirm host setup, site access
or a successful sync. You can leave every service off.

Version 1.2.1 uses Chrome’s alarms permission to send a fixed presence message
to Market on this PC at `127.0.0.1:5100` at installation, Chrome startup and
once a minute. Opening the popup also sends the signal and restores a missing
alarm. Reload the unpacked extension at `chrome://extensions` after updating.
The message contains no preferences, sessions or account data.
You can use Trades with Market closed. Disable the extension to stop the signal.

## Set up

1. Keep `extension` inside `Trade Bot Ecosystem`. For Market, place `Rolimons Ecosystem` beside `Trade Bot Ecosystem` in the same parent folder. Open each app you use once to create its settings, then close it. Use only your own account and a trusted PC. Source and packaged settings can both be updated when present.
2. In `chrome://extensions`, enable Developer mode, choose **Load unpacked**,
   and select this `extension` folder.
3. Copy its extension ID and run `install_host.bat` from the same folder.
   The native helper requires Python 3.
4. Open the extension popup. Select the services you want, then **Save preferences**.
   Chrome asks for access to those sites only. Saving does not copy sessions.
5. Select **Sync now**, or explicitly enable **Sync automatically** for browser
   startup and session changes. Automatic sync also starts off.

| Service | Values copied | Local destination |
| --- | --- | --- |
| Roblox | `.ROBLOSECURITY` and signed-in account ID | Limdex Trades and existing Limdex Market configs |
| Rolimons | `_RoliData` and `_RoliVerification` | Limdex Trades; verification also goes to Limdex Market |
| RoUtility | Secure HttpOnly cookies for `routility.io`, excluding Cloudflare | Limdex Market's local session file |
| Adurite | Cookies for `adurite.com` and its subdomains, including clearance | Existing Limdex Market configs |

The selected services work independently; Roblox sign-in is required only for
Roblox sync. Roblox is contacted directly for its account ID. The local host
writes selected values to unencrypted app files; no project server receives
credentials. Chrome storage holds preferences and status, not session values.
TOTP secrets and Cloud API keys are left unchanged.

Uncheck a service and save to stop future transfers and remove its site access.
Previously saved app credentials remain until changed in the apps' Settings.
A RoUtility logout clears its local session file when RoUtility automatic sync
is enabled. Other missing/removed sessions do not overwrite good saved values.

**OFF** means no services are enabled; **OK** means the local sync completed;
**!** means sign-in/site access or app setup needs attention; **ERR** means the
local sync failed. Open the popup for details. No desktop service is started
and no trades, ads, or messages are sent by this extension.

## Remove the helper

Disable automatic sync and uncheck every service. Save preferences, then
remove Credential Sync at `chrome://extensions`. Run `uninstall_host.bat`
from this folder before moving or deleting it. The installer needs
`python` on PATH and registers only the current Windows user's Chrome host.
The uninstaller removes that registration and its generated JSON manifest.
It leaves any older registrations in other browsers or system accounts alone.

Removing the helper leaves previously saved local app settings intact.
If a session may have been exposed, revoke it with its provider. Close both
apps before removing any remaining private copies, including backups.
