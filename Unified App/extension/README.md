# Unified App Credential Sync (Chrome extension)

Install once:

1. Open `chrome://extensions`
2. Enable **Developer mode** (top right)
3. Click **Load unpacked** and select this `extension\` folder
4. Copy the extension ID shown on the extension card
5. Run `install_host.bat` (double-click) and paste the ID when prompted -
   this registers the native messaging host for your user account
6. Restart Chrome so the registration is picked up

That's it. On every real `.ROBLOSECURITY` change (and on browser start) the
extension hands your cookie, resolved user id, and Rolimons `_RoliData` /
`_RoliVerification` to a small local helper (`native_host.py`) which merges
them straight into the app's `config.json`. No polling, no open app needed.

Badge: OK = pushed, ERR = host not reachable (run install_host.bat), ! = not
logged in.

Note: the running Unified App re-reads its config constantly - freshly synced
credentials apply without restarting it (unless a trade send is mid-run).

Note: the TOTP secret (`opt_secret`) and Cloud API key cannot be read from a
browser - set those once in `data\config.json`; they essentially never change.
