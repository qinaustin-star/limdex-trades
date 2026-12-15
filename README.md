# Limdex Trades

Review both sides of a Roblox limiteds trade, exclude one owned copy and prepare a queue of potential matches on Windows.

![Inventory with serial 42 excluded](docs/screenshots/owned-copies.png)

[More offline examples](docs/screenshots.md) · [Architecture](docs/architecture.md) · [Limdex projects](https://github.com/qinaustin-star/limdex)

## Verify the source and ZIP

Windows packages are built from source. No direct Windows binary download is offered. With repository access, check the owner and project against `qinaustin-star/limdex-trades`. Start in an empty folder and save the commit ID.

```powershell
git clone https://github.com/qinaustin-star/limdex-trades.git "Trade Bot Ecosystem"
Set-Location -LiteralPath "Trade Bot Ecosystem"
git rev-parse HEAD
```

Follow the instructions below to [build the Windows package](#build-and-test-from-source). In PowerShell, run these commands from the checkout where you built the ZIP.

```powershell
(Get-FileHash -Algorithm SHA256 .\build\release\trade-bot-ecosystem-windows-x64.zip).Hash
Get-Content -LiteralPath .\build\release\trade-bot-ecosystem-windows-x64.zip.sha256
```

Compare all 64 hexadecimal characters before extracting. Check that `commit` in the extracted `BUILD.json` matches the revision you built. Stop if either check fails. A matching hash alone cannot identify the publisher.

## Start on Windows x64

Install any missing [Visual C++ v14 x64](https://aka.ms/vc14/vc_redist.x64.exe) and [WebView2 Evergreen](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) runtimes from Microsoft. The ZIP includes Python.

Use a fresh installation folder away from the source checkout and older settings. Extract the entire ZIP into `Trade Bot Ecosystem\dist`. Keep `UnifiedApp.exe` beside `_internal`. Read `README.txt` and the Windows component terms in `THIRD_PARTY_NOTICES.txt` before use. Back up the old installation with the app closed before updating. Startup can contact providers. Leave account fields empty on first inspection.

Open **Review** to compare proposals. In **Send**, select **Inventory** and exclude any copy you want to keep. **Prepare** looks up matches. **Start send** can send real trades. Check [recipient filters and provider limits](docs/setup.md#optional-recipient-filters) before enabling lookups.

[Credential Sync](extension/README.md) is optional and starts off. The archived v0.1.2 ZIP includes it under `extension`. Current Windows builds leave it in the source checkout. The old installer attempts registration across browsers and machine-wide locations. It can copy sessions into unencrypted settings. Catalog is separate.

## Build and test from source

In a fresh Windows checkout named `Trade Bot Ecosystem`, use Python 3.12 and a separate environment. See [setup](docs/setup.md) for runtime files and optional sibling paths.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pip check
python -m playwright install chromium
python tools/run_checks.py
```

To build a ZIP, open PowerShell in a clean checkout without a `.venv` folder. If you ran the tests above, clone the project into a separate folder first and confirm the commit ID. The first command downloads Astral’s Windows x64 build of Python 3.12.16 with OpenSSL 3.5.10. It verifies the pinned SHA-256 before unpacking into `build/release-python` and creating `.venv`. Use `--archive PATH` for a cached copy.

```powershell
python -I tools/release_env.py
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock.txt
python -m pip check
.\build.bat
python tools/prepare_release.py --exe UnifiedApp.exe
```

Use only the ZIP in `build/release` for distribution. The local `dist` folder can contain extra Microsoft runtime files or user data. Keep the notices and separate library sources together. Read the [redistribution terms](docs/attribution.md) before sharing a build.

[History](https://github.com/qinaustin-star/limdex-trades/commits/main/) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE) · [Third-party terms](docs/attribution.md)
