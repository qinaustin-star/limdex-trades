# Limdex Trades

Review both sides of a Roblox limiteds trade, exclude one owned copy and prepare a queue of potential matches on Windows.

![Inventory with serial 42 excluded](docs/screenshots/owned-copies.png)

[More offline examples](docs/screenshots.md) · [Architecture](docs/architecture.md) · [Limdex projects](https://github.com/qinaustin-star/limdex)

Limdex is for ages 13+. If you’re 13–17, a parent or legal guardian must review and accept the [Terms of Use](https://limdex.app/docs-terms.html) with you before you use Limdex. They must also accept Roblox’s terms on your behalf for Roblox use. The [service terms](https://github.com/qinaustin-star/limdex/blob/main/site/guides.json) are separate from the MIT license for the source code. Follow each provider’s rules and use automation only with permission.

## Verify the source and ZIP

These instructions build a Windows ZIP from source. Limdex does not distribute Windows binaries on GitHub. Check the owner and project against `qinaustin-star/limdex-trades`. Start in an empty folder and save the commit ID.

```powershell
git clone https://github.com/qinaustin-star/limdex-trades.git "Trade Bot Ecosystem"
Set-Location -LiteralPath "Trade Bot Ecosystem"
git rev-parse HEAD
```

Follow the instructions below to [build the Windows package](#build-and-test-from-source). In PowerShell, set `$arch` to the architecture you built and run these commands from that checkout.

```powershell
$arch = 'x64'  # or 'x86' for the 32-bit build
$zip = ".\build\release\trade-bot-ecosystem-windows-$arch.zip"
(Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash
Get-Content -LiteralPath "$zip.sha256"
```

Compare all 64 hexadecimal characters before extracting. Check that `commit` and `platform` in the extracted `BUILD.json` match the revision and architecture you built. Stop if either check fails. A matching hash alone cannot identify the publisher.

<a id="start-on-windows-x64"></a>

## Start on Windows

Check **Settings → System → About → System type**. Choose **x64** on 64-bit Intel or AMD Windows. Choose **x86** for the 32-bit app.

The ZIP includes Python. Install [WebView2 Evergreen](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) and the Microsoft Visual C++ v14 runtime that matches the **app**, [x64](https://aka.ms/vc14/vc_redist.x64.exe) or [x86](https://aka.ms/vc14/vc_redist.x86.exe).

Use a fresh installation folder away from the source checkout and older settings. Extract the entire ZIP into `Trade Bot Ecosystem\dist`. Keep `UnifiedApp.exe` beside `_internal`. Read `README.txt` and agree to the Windows component conditions in `THIRD_PARTY_NOTICES.txt` before use. Distributors must obtain the required agreement for each build before delivery. Back up the old installation with the app closed before updating. Startup can contact providers. Leave account fields empty on first inspection.

Open **Review** to compare proposals. Focus a card and press **Enter** to edit or **Ctrl+D** to open an editable copy. Change an item or Robux amount before choosing **Add trade**. In **Send**, select **Inventory** and exclude any copy you want to keep. **Prepare** looks up matches. **Start send** can send real trades. Check [recipient filters and provider limits](docs/setup.md#optional-recipient-filters) before enabling lookups.

[Data from RoUtility](https://routility.io/) includes item prices, badges, acronyms and the value rankings used by the optional recipient filter.

[Troubleshoot startup, remove local data or reinstall](docs/setup.md#recovery-and-removal)

## Windows updates

When a newer release with signed update metadata is available, select the download arrow to see [what changed](CHANGELOG.md). Choose **Build update**, then **Restart and update** when your work is saved and tasks are stopped. **Settings → Check for updates** checks manually.

The app builds locally with Git and Python 3.12 on Windows x64. [Update requirements and recovery](docs/setup.md#windows-updates)

## Optional Chrome extension

[Credential Sync](extension/README.md) is the cookie importer for Trades and Market. It lives in the `extension` folder of this source checkout. Choose which services to sync on your own PC. All services and automatic sync start off. Session data goes into unencrypted local files. Catalog works independently.

## Build and test from source

In a fresh Windows checkout named `Trade Bot Ecosystem`, use 64-bit Python 3.12 and a separate environment. See [setup](docs/setup.md) for runtime files and optional sibling paths.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pip check
python -m playwright install chromium
python tools/run_checks.py
```

To build a ZIP on Windows x64, open PowerShell in a fresh checkout for each architecture, separate from your test environment. Set `$arch` to `x64` or `x86`. The setup script verifies Astral’s Python 3.12.16 archive with OpenSSL 3.5.10 before creating `build/release-python` and `.venv`. Use `--archive PATH` for a cached copy.

```powershell
$arch = 'x64'  # or 'x86'
python -I tools/release_env.py --arch $arch
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock.txt
python -m pip check
.\build.bat
python tools/prepare_release.py --exe UnifiedApp.exe --arch $arch
```

Use only the ZIP in `build/release` for distribution. The local `dist` folder can contain extra Microsoft runtime files or user data. Keep the notices and separate library sources together. Read the [redistribution terms](docs/attribution.md) before sharing a build.

[History](https://github.com/qinaustin-star/limdex-trades/commits/main/) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE) · [Third-party terms](docs/attribution.md)
