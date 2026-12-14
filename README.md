# Limdex Trades

Review both sides of a Roblox limiteds trade, exclude one owned copy and prepare a queue of potential matches on Windows.

![Inventory with serial 42 excluded](docs/screenshots/owned-copies.png)

[More offline examples](docs/screenshots.md) · [Architecture](docs/architecture.md) · [Limdex projects](https://github.com/qinaustin-star/trading-ecosystem)

## Verify a download

[Private releases](https://github.com/qinaustin-star/trade-bot-ecosystem/releases) require repository access. Check that the owner and repository match `qinaustin-star/trade-bot-ecosystem`. Compare the exact filename and tag, then run `Get-FileHash -Algorithm SHA256 .\trade-bot-ecosystem-windows-x64.zip` in PowerShell. Match the entire digest to the one published for that ZIP before extraction. Stop on a mismatch. A fork or a local build has its own provenance. A checksum alone does not authenticate the publisher.

## Start on Windows x64

Extract the complete ZIP to a new writable folder. Keep `UnifiedApp.exe` beside `_internal` and follow `README.txt`. Back up the old folder with the app closed before updating. Launching the app can contact providers. Leave account fields empty on first inspection.

Open **Review** to compare proposals. In **Send**, select **Inventory** and exclude any copy you want to keep. **Prepare** looks up matches. **Start send** can send real trades. Check [recipient filters and provider limits](docs/setup.md#optional-recipient-filters) before enabling lookups.

[Credential Sync](extension/README.md) is optional, starts off and comes from the source checkout. It can copy sessions into unencrypted settings. Catalog is separate.

## Build and test from source

In a fresh Windows checkout named `Trade Bot Ecosystem`, use Python 3.12 and a separate environment. See [setup](docs/setup.md) for runtime files and optional sibling paths.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pip check
python -m playwright install chromium
python tools/run_checks.py
.\build.bat
python tools/prepare_release.py --exe UnifiedApp.exe
```

Use a clean environment with `requirements.lock.txt` for a release build. Check the resulting `dist` before launching anything. Never package an installation with user data.

[History](https://github.com/qinaustin-star/trade-bot-ecosystem/commits/main/) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE) · [Third-party terms](docs/attribution.md)
