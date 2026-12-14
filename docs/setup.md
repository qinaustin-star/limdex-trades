# Setup

Windows and Python 3.12 are the primary development target. Use a virtual
environment. Native desktop behavior has not been validated on macOS/Linux.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock.txt
New-Item -ItemType Directory -Force data | Out-Null
Copy-Item resources/Values.txt data/Values.txt
python main.py
```

The application starts a loopback-only Flask UI inside pywebview. Enter your
own configuration in Settings. A clean clone contains no credentials or
historical account data. Legacy migration is optional; old scripts are not
required to install the application.

```powershell
.\build.bat
```

Keep the executable with its companion `_internal` folder. Runtime `data/`
belongs to the installation that created it; back it up before moving or
replacing an installation. Do not upload that folder.

For both desktop apps and native messaging, use these sibling directory names:

```powershell
git clone https://github.com/qinaustin-star/rolimons-app.git "Rolimons Ecosystem"
git clone https://github.com/qinaustin-star/trade-bot-ecosystem.git "Trade Bot Ecosystem"
git clone https://github.com/qinaustin-star/rolimons-extension.git "Rolimons Extension"
```

To install the catalog export host, follow the extension README. The Trade
Bot's credential-sync extension is a separate optional extension in its
`extension/` directory; use that directory's installer and your own extension ID.
It starts off. Open its popup, choose services, save preferences to grant site
access, then use Sync now or explicitly enable automatic sync.

## Optional recipient filters

Open **Settings > Sender > Recipient filters** or choose **Recipient filters**
in the Send step's **Run settings**. Import a UTF-8 CSV with this header and
one row per user. These sample rows use fictional data.

```csv
user_id,inventory_value,trade_ads
101,45000,12
102,72000,
103,,0
```

- Supply positive, unique Roblox user IDs and at least one metric per row.
  Use whole numbers without currency symbols or thousands separators. Blank
  means unknown. Zero is a known value. Keep the same inventory valuation
  and ad-count time period across all rows.
- The app uses your figures as supplied. It does not fetch or refresh these
  metrics. Use a fresh export when values change. Imports replace the entire
  local file, up to 50,000 rows and 2 MiB.
- Enter minimums or maximums and choose **Save changes**. Both endpoints
  count. Leaving all four limits blank turns filtering off and skips CSV
  reads during preparation.
- By default an active limit excludes users with missing data for that
  metric, including users missing from the file. **Allow missing data** lets
  them through only if all their known metrics meet the active limits.
  Preparation stops if the CSV is unreadable or an active metric has no
  values anywhere in the file.
- The app checks eligibility before capping owner lists and again before
  sending. Existing exclusions still apply. Stop a run, including one
  awaiting review, before changing the data or limits.

**Import CSV** and **Clear data** act immediately. Clearing removes only the
app's local copy at `data/recipient_metrics.csv`. It leaves the original CSV
and saved limits intact. Keep these files private.

## Tests

```powershell
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python tools/run_checks.py
```

This runner uses a disposable source copy and blocks external Python TCP and native curl HTTP
connections (loopback remains available for browser/asyncio infrastructure). Some integration/parity checks depend on a specifically named
sibling repository and can skip when it is absent. The repository Actions page records current check results.

## Drop-detection tier file

The checked-in `resources/Values.txt` is a starting tier table, not a live feed.
Review it before use. For a source installation, copy it to `data/Values.txt`
as shown above. For an executable installation, place it in that installation's
runtime `data/` folder beside the executable. Builds do not seed this file.

Without a usable tier table, the legacy detector skips filtering and returns
unfiltered candidates; enabling the checkbox alone does not establish that the
filter ran. Inspect generation diagnostics and keep the table up to date.
Existing configurations and exclusions are never supplied by this repository.
