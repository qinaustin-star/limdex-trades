# Unified App

One desktop app for the whole trading pipeline: Downgrade combos, Upgrades,
CCID exclusion gate, and the autonomous trade sender - built as a single exe.

## First run

On first launch the app looks next to its folder for your old configs and
migrates them into `data\config.json` (read-only - originals are never touched):

- `..\Trade Bot\config.json` -> credentials, Rolimons cookies, limits, delays, filters, Discord webhook
- `..\Trade Maker\Trade Makers\Upgrade Maker\upgrade_config.json` -> finder settings, blacklists, drop detection

Google Sheets and sharking settings are intentionally dropped.
If no legacy configs are found you get defaults - paste credentials in Settings.

## Wizard flow

1. **Mode** - pick Downgrade or Upgrade, enter your Roblox user id
2. **CCID gate** - fresh fetch of your tradable instances; check a copy to
   EXCLUDE it (on-hold copies, rare serials). Exclusions persist and apply to
   finders AND the send pass
3. **Finder** - Downgrade: type a value on each item you'd trade away, click
   *Set targets* and enter totals for 2/3/4-item combos (blank size = skipped).
   Upgrade: runs from your migrated config using real Rolimons values
4. **Review** - remove rows, add custom trades, rename groups inline
   (auto-names look like `DownChest1` / `UpZeta1`)
5. **Queue** - persisted locally, survives restarts
6. **Final gate** - re-fetch right before sending (holds change!)
7. **Send** - autonomous run with live log; use *Dry run* to test the full
   path without sending anything

## Data layout (`data\`)

| file | purpose |
|---|---|
| `config.json` | unified config (migrated on first run) |
| `trade_groups.json` | named trade groups (name / offer / require schema) |
| `queue.json` | wizard queue |
| `exclusions.json` | CCID exclusions (seeded from both legacy blacklists) |
| `sent_trades.json` | trade history (same format as Trade Bot used) |
| `users.txt` | candidate priority list written each run |
| `Values.txt` | drop-detection tiers (seeded verbatim from Upgrade Maker) |
| `item caches\` | owner cache (TTL 1h), same behavior as before |

When running the packaged exe, `data\` is created next to the exe.

## Build the exe

```
build.bat
```

produces `dist\UnifiedApp.exe` (onefile, windowed).

## Run from source

```
python main.py
```

## Tests

```
python -m unittest discover -s tests
```
