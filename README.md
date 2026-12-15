# Limdex Trades

Review both sides of a Roblox limiteds trade, exclude one owned copy and prepare a queue of potential matches on Windows.

![Inventory with serial 42 excluded](docs/screenshots/owned-copies.png)

[More offline examples](docs/screenshots.md) · [Architecture](docs/architecture.md) · [Limdex projects](https://github.com/qinaustin-star/trading-ecosystem)

## Verify a download

[Private releases](https://github.com/qinaustin-star/trade-bot-ecosystem/releases) require repository access. Check that the owner and repository match `qinaustin-star/trade-bot-ecosystem`. Compare the exact filename and tag, then run `Get-FileHash -Algorithm SHA256 .\trade-bot-ecosystem-windows-x64.zip` in PowerShell. Match the entire digest to the one published for that ZIP before extraction. Stop on a mismatch. A fork or a local build has its own provenance. A checksum alone does not authenticate the publisher.

## Start on Windows x64

Install any missing [Visual C++ v14 x64](https://aka.ms/vc14/vc_redist.x64.exe) and [WebView2 Evergreen](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) runtimes from Microsoft. The ZIP includes Python.

Extract the complete ZIP to a new writable folder. Private v0.1.2 already contains `Trade Bot Ecosystem\dist`. For a flat local ZIP, create that layout for optional integrations. Keep `UnifiedApp.exe` beside `_internal` and read the included instructions. Back up the old folder with the app closed before updating. Launching the app can contact providers. Leave account fields empty on first inspection.

Open **Review** to compare proposals. In **Send**, select **Inventory** and exclude any copy you want to keep. **Prepare** looks up matches. **Start send** can send real trades. Check [recipient filters and provider limits](docs/setup.md#optional-recipient-filters) before enabling lookups.

[Credential Sync](extension/README.md) is optional and starts off. Private v0.1.2 includes it under `extension`. Current Windows builds leave it in the source checkout. The old installer attempts registration across browsers and machine-wide locations. It can copy sessions into unencrypted settings. Catalog is separate.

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

Start a release build in a separate clean checkout. The first command downloads Astral’s Windows x64 build of Python 3.12.16 with OpenSSL 3.5.10. It verifies the pinned SHA-256 before unpacking into `build/release-python` and creating `.venv`. Use `--archive PATH` for a cached copy.

```powershell
python -I tools/release_env.py
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock.txt
python -m pip check
.\build.bat
python tools/prepare_release.py --exe UnifiedApp.exe
```

Use only the ZIP in `build/release` for distribution. The local `dist` folder can contain extra Microsoft runtime files or user data. Keep the notices and separate library sources together. Read the [redistribution terms](docs/attribution.md) before sharing a build.

[History](https://github.com/qinaustin-star/trade-bot-ecosystem/commits/main/) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE) · [Third-party terms](docs/attribution.md)
