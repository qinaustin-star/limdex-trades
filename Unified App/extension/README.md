# Unified App Credential Sync (Chrome extension)

Install once:

1. Open `chrome://extensions`
2. Enable **Developer mode** (top right)
3. Click **Load unpacked** and select this `extension\` folder

That's it. The extension pushes your fresh `.ROBLOSECURITY`, resolved user id,
and Rolimons `_RoliData` / `_RoliVerification` into the Unified App whenever
they change, every 15 minutes, and on browser start. Badge shows OK when a
sync lands.

Requires the Unified App to be running (it scans ports 5000-5020).

Note: the TOTP secret (`opt_secret`) and Cloud API key cannot be read from a
browser - set those once in `data\config.json`; they essentially never change.
