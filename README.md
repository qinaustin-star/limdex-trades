# Trade Bot Ecosystem

[![Checks](https://img.shields.io/badge/Checks-GitHub_Actions-2088FF)](https://github.com/qinaustin-star/trade-bot-ecosystem/actions)
![Windows](https://img.shields.io/badge/platform-Windows-0078D6) ![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Generate, review, prepare and send Roblox limited-item trade proposals from a Windows desktop app.

[Download for Windows](https://github.com/qinaustin-star/trade-bot-ecosystem/releases/latest) · [Setup](docs/setup.md) · [Trading Ecosystem](https://github.com/qinaustin-star/trading-ecosystem)

![Trade Bot Ecosystem](docs/screenshots/review.png)

*Example data. [More screenshots](docs/screenshots.md).*

## Features

- **Generate** downgrade combinations and upgrade candidates with provider pricing and filters.
- **Review** proposals, edit trades and stage a queue.
- **Filter recipients** automatically by [Rolimon’s inventory value and trade-ad count](docs/setup.md#optional-recipient-filters) during preparation in the source version.
- **Prepare** candidate owners and inspect matches before sending.
- **Protect** individual owned copies, including rare serial numbers.
- **Send** a prepared run, follow progress, stop it and restore unfinished work.

## Quick start

Windows and Python 3.12:

```powershell
git clone https://github.com/qinaustin-star/trade-bot-ecosystem.git "Trade Bot Ecosystem"
cd "Trade Bot Ecosystem"
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
New-Item -ItemType Directory -Force data | Out-Null
Copy-Item resources/Values.txt data/Values.txt
.\.venv\Scripts\python.exe main.py
```

Enter your own configuration in Settings. See [setup](docs/setup.md) for
drop-detection tiers, sibling integrations and troubleshooting.

## Windows package

Download the ZIP and checksums from [Releases](https://github.com/qinaustin-star/trade-bot-ecosystem/releases/latest).
Extract everything and follow `README.txt`; keep `UnifiedApp.exe` beside
`_internal`. To build locally, run `.\build.bat`.

The optional [Credential Sync extension](extension/README.md) lets you choose
which browser sessions to copy locally. Sync starts off.

[Architecture](docs/architecture.md) · [Checks](https://github.com/qinaustin-star/trade-bot-ecosystem/actions)
· [Commit history](https://github.com/qinaustin-star/trade-bot-ecosystem/commits/main/)
· [Issues](https://github.com/qinaustin-star/trade-bot-ecosystem/issues)

Part of [Trading Ecosystem](https://github.com/qinaustin-star/trading-ecosystem).

[Attribution](docs/attribution.md) · [Security](SECURITY.md)
· [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
