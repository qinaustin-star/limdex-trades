# Setup

For a packaged Windows installation, follow the [Windows instructions](../README.md#start-on-windows).
Install missing Microsoft runtimes before opening the executable. Extract the entire ZIP into one folder.

Limdex is for ages 13+. If you’re 13–17, a parent or legal guardian must review and accept the [Terms of Use](https://limdex.app/docs-terms.html) with you before you use Limdex. They must also accept Roblox’s terms on your behalf for Roblox use. The [service terms](https://github.com/qinaustin-star/limdex/blob/main/site/guides.json) are separate from the MIT license for the source code.

## Windows updates

The packaged app checks its public GitHub release at launch and every 12 hours. It sends no settings or account information. The arrow appears only for a newer stable release with a valid signature. A missing release or failed check leaves the app running. Development runs skip automatic checks.

If the app requests a signed package, keep your current installation until one is available. Back up your data, verify the new ZIP and extract it to a separate folder. In the EXE’s Properties, check **Digital Signatures** for a valid signature from the expected publisher before opening it. A locally compiled update would lose that signature.

For unsigned builds with **Build update** available:

1. Back up your data. On Windows x64, put Git and Python 3.12 on PATH. Use a writable local folder and the [build prerequisites](../README.md#build-and-test-from-source).
2. Select the arrow and read the release notes. **Build update** checks the signed commit against its Git tag and builds the same architecture in a separate folder. This downloads source, Python and dependencies from GitHub and PyPI. Keep the app open until the build finishes.
3. Save your work and stop active tasks. **Restart and update** verifies the files again, replaces the app and keeps the prior program files in a neighboring `Limdex-recovery-…` folder. Keep your separate data backup until you have confirmed your settings.

If replacement fails, check the recovery folder before reopening. To roll back, quit the app and use the old program files together with their matching data backup. A fresh manual build also works if automatic checks are unavailable.

The updater builds from signed source metadata. It never downloads a prebuilt Windows ZIP. Review the Windows conditions in `THIRD_PARTY_NOTICES.txt` before using the build. If you distribute a ZIP, obtain each recipient’s agreement for that exact build first.

## Recovery and removal

- **Cannot start**. Check that the app folder is writable and contains both the executable and `_internal`. Install the [Microsoft runtimes](../README.md#start-on-windows). If port 5000 is busy, close any other instance you control and retry. Keep `app.log` private.
- **Unreadable settings**. Close the app and preserve the whole folder. Restore `data/config.json` from a known good backup of this installation. If none exists, extract a clean copy under an empty parent folder and reconfigure it. Check your settings before starting any task.
- **Remove access**. Stop tasks. Disable Credential Sync before clearing credentials. Remove the optional extensions you installed and use their matching host uninstallers. Disconnect unwanted Discord destinations only if both apps should stop using them. Revoke webhooks in Discord and sessions at each provider when retiring access.
- **Remove local data**. Quit the app. The ZIP is portable. Remove its extracted folder after backing up anything you need. Review source `data`, `dist/data`, logs, recovery folders, backups and the Recycle Bin for remaining private copies. Keep shared Discord data in `%LOCALAPPDATA%\Limdex\Discord` if either app still needs it. Remove that folder only when retiring both apps’ connections.
- **Reinstall**. Extract the whole verified ZIP into an empty folder. Open it with no old profile nearby to start fresh, or restore your matching `data` backup before launch. Check your account and destinations before resuming.

## Run from source

These development steps use Windows x64 and 64-bit Python 3.12. Use a virtual
environment. Native desktop behavior has not been validated on macOS/Linux.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock.txt
python main.py
```

The application starts a loopback-only Flask UI inside pywebview. Enter your
own configuration in Settings. A clean clone contains no credentials or
historical account data. First launch can automatically import settings from legacy scripts nearby
and copy the parent’s `data` folder into `dist` if `dist/data` does not exist.
An existing `dist/data` is left in place. Use an empty parent folder for a clean first launch. An ordinary startup may contact providers.

```powershell
.\build.bat
```

Keep the executable with its companion `_internal` folder. Runtime `data/`
belongs to the installation that created it; back it up before moving or
replacing an installation. Do not upload that folder.

For both desktop apps and native messaging, use these sibling directory names:

```powershell
git clone https://github.com/qinaustin-star/limdex-market.git "Rolimons Ecosystem"
git clone https://github.com/qinaustin-star/limdex-trades.git "Trade Bot Ecosystem"
git clone https://github.com/qinaustin-star/limdex-catalog.git "Rolimons Extension"
```

The optional Catalog host stages exports for Market only. Use the GitHub companion for staging. Adurite requires 18+. The Trade
Bot's credential-sync extension is a separate optional extension in its
`extension/` directory; use that directory's installer and your own extension ID.
It starts off. Open its popup, choose services, save preferences to grant site
access, then use Sync now or explicitly enable automatic sync.

## Preparing a send

Open **Send** to check the staged queue against local owner and recipient
records. **Users** marks these provisional matches **Cached**. Opening
the tab spends no player lookup quota.

Choose **Prepare** to check missing data and review matches before sending.
Search by username, ID, trade, or item as results arrive. The numbers appear
once the full list is in priority order. Preparation alone sends no trades.

**Start send** authorizes live trades. You can confirm it while preparation
is running or wait for review. Both paths use the same worker and matches.
A fixed startup delay begins on approval and runs alongside any remaining
preparation. **Auto** checks holds during matching and calculates the rolling
24-hour wait from the final list and send limits. Use **Stop** to cancel.

## Optional recipient filters

Open **Settings > Sender > Recipient filters** or use **Recipient filters**
in the Send step’s **Run settings**. Enter whole numbers and choose **Save
changes**. Both endpoints count. Zero is valid. Leave all four fields
blank to skip profile lookups and cache reads.

Keep the limits blank unless you have permission for automated access.
[Rolimon’s terms](https://www.rolimons.com/termsandprivacy) restrict
automated access to the site and its APIs, including owner pages.

**Prepare** or a direct **Start send** checks Rolimon’s player info for matching owners.
One anonymous request per uncached player returns
inventory value (`value`) and total trade ads (`num_trade_ads`). These are
Rolimon’s figures, which can lag the live inventory. A private inventory
counts as an unknown value. **Allow missing data** skips unknown fields.
Every known field must still pass its limits.

The app checks ownership, quantities and any top-value exclusions first.
For single-copy trades it stops at the first 100 eligible owners. It
reuses each decision across the prepared run, including review and sending.
Stop and prepare again to change the limits.

- The first run may take longer for new players or restrictive filters.
  The run log shows how many profiles were fetched and reused.
- A minimum of zero still checks that the metric is known. With **Allow
  missing data** on and only zero minimums, everyone passes those limits,
  so the app skips profile requests entirely.
- The app saves user IDs, timestamps and the two metrics in
  `data/recipient_profiles_v1.json` for reuse for 30 minutes. Keep it
  private. Close the app and remove this file to force fresh lookups.
  Old CSV files are ignored.
- The app starts at most 38 profile requests per rolling 61 seconds,
  including retries. It shares this limit across preparations in the same
  session and respects longer waits from Rolimon’s. After the first
  uncached counter it can check up to eight profiles at once.
- When the limit is reached, a countdown appears and checks resume
  automatically. You can search existing matches or press **Stop**.
  If Rolimon’s still rejects a lookup after two rate-limit retries, or a
  lookup fails, preparation stops before sending. **Allow missing data**
  does not override a service error.

## Discord notifications on Windows

In **Settings**, open Discord and select **Connect Discord**. Pick a channel where you can manage webhooks and authorize the connection. Choose a private channel if alerts include trade or account details. Select **Send test alert** to post a single message.

Trades sends all updates to one channel. The starred option follows the shared default in Market. Pick another saved channel or choose **Connect another channel…** to send Trades updates there instead. The change takes effect immediately and leaves Market’s alert assignments alone. Use **Manage** to rename the channel in both apps.

The first connection takes over from the advanced bot settings. **Disconnect** forgets that channel on this PC in both apps. Its assigned alerts stop until reassigned. Disconnecting does not reactivate the old bot. To revoke a webhook, remove it in the Discord server’s integration settings. Discord issues a new webhook on every authorization, even if you choose the same channel again.

### For maintainers

Register one Discord application for both apps. Add `http://127.0.0.1:51743/discord/callback` to its OAuth2 redirects. Set `LIMDEX_DISCORD_CLIENT_ID` to the public Application ID for local runs. For a distributed build, set `APPLICATION_ID` in `core/discord_oauth.py` in both projects before packaging. The connection button is unavailable without a valid ID. Keep secrets out of builds.

The desktop app uses [Discord’s webhook flow](https://docs.discord.com/developers/topics/oauth2#webhooks) with S256 PKCE. It opens a temporary loopback listener for a single request and waits up to five minutes. Only one desktop app can start authorization at a time.

## Tests

```powershell
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python tools/run_checks.py
```

This runner tests a disposable source copy. It blocks provider DNS and
socket calls and native curl HTTP, and restricts Chromium networking. The
loopback UI and mocked browser routes remain available.

## Check a package

Follow the [release build steps](../README.md#build-and-test-from-source) in
a fresh checkout for each target. Select x64 or x86 before creating the
environment and use the same target when packaging.
The ZIP and its checksum and build record appear under `build/release`.
Check the source commit in `BUILD.json` and each entry in `SHA256SUMS.txt`.
These records do not authenticate the publisher.

For a local launch check, extract to a disposable folder without previous
settings. Run `.\UnifiedApp.exe --offline-check`. This skips provider warmup and
restricts the app's network calls to loopback. Use only blank settings.
This diagnostic still writes local files and does not replace OS isolation.

## Finder lists

In Upgrade or Downgrade settings, search by name, acronym or ID. You
can paste several IDs separated by spaces, commas or line breaks. Select
the × on an item to remove it, then save your changes.

An **Only include** list takes precedence over **Excluded items** in that
finder. The separate drop check still applies to included items.

## Drop-detection tiers

Rolimon's and RoUtility use the same 41 fixed levels from 3,000 through
100,000. One-off assigned values and empty levels leave the thresholds
unchanged. Items above 100,000 are skipped by default. USD mode skips
drop detection. RoUtility reports incomplete coverage when no assigned
values are available.

Choose exceptions in each provider's Drop Detection settings. These
items bypass the drop check in Upgrade and Downgrade. Other filters
still apply.

Trades leaves any old `data/Values.txt` untouched and ignores its contents.
The Windows package keeps `resources/Values.txt` for older updaters only.
