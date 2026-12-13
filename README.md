# Trade Bot Ecosystem

A Windows desktop app for generating, reviewing, staging, preparing and
sending Roblox limited-item trade proposals. It grew from separate trade
makers, a sending script and an owned-copy exclusion tool.

![Trade review with example data](docs/screenshots/review.png)

## Workflow

- **Generate:** downgrade combinations and upgrade candidates, with filters,
  valuation sources and optional overrides.
- **Review:** compare proposals, edit/remove trades and stage a send queue.
- **Prepare:** gather candidate owners and inspect matches before starting.
- **Send:** explicitly start a prepared run, follow progress and stop it.

Per-copy exclusions protect selected owned instances, including rare serials.
Holds and failed inventory retrievals are handled separately. Workspaces can
restore unfinished work; recovery requires fresh preparation and never starts
sending automatically. Copy exclusions are session state.

## Run and build

[Setup and tests](docs/setup.md) · [Architecture](docs/architecture.md)
· [Screenshot gallery](docs/screenshots.md) · [Validation](docs/validation.md)

The UI runs locally at `127.0.0.1:5000`. The current build produces an
executable with an `_internal` folder. Both are needed when moving it.

Drop detection requires the tier-file step in [setup](docs/setup.md).

## Project status

This is a development snapshot, not a certified live-trading release.
Screenshots use example data; matched recipients and simulated progress are
not successful transactions or software-user counts. Live preparation,
limits, sending and recovery need account-specific validation.

The project is personal software; no external adoption is claimed.
[Development history](docs/development-history.md) records the supported
chronology and deliberate choices without importing private working history.

Part of [Trading Ecosystem](https://github.com/qinaustin-star/trading-ecosystem).
The catalog export extension and this app's credential-sync extension are
different components. See [architecture](docs/architecture.md).

## Attribution and responsible use

This project is not affiliated with Roblox or the valuation/market providers.
Review their current account-automation rules before use. Configure only
accounts and credentials you are authorized to use.

[Attribution](docs/attribution.md) · [Security](SECURITY.md)
· [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
