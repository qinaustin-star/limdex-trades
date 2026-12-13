# Trade Bot Ecosystem

A Windows desktop app for generating, reviewing, preparing and sending
Roblox limited-item trade proposals.

![Trade review](docs/screenshots/review.png)

## Workflow

- **Generate:** downgrade combinations and upgrade candidates, with filters,
  valuation sources and optional overrides.
- **Review:** compare proposals, edit/remove trades and stage a send queue.
- **Prepare:** gather candidate owners and inspect matches before starting.
- **Send:** start a prepared run, follow progress and stop it.

Per-copy exclusions protect selected owned instances, including rare serials.
Workspaces can restore unfinished work; recovery requires fresh preparation
and never starts sending automatically. Copy exclusions are session state.

## Setup

See [setup](docs/setup.md) for installation, drop-detection tiers, building and
tests. The UI uses `127.0.0.1:5000`. Keep the executable with its `_internal`
folder when moving an installation.

[Screenshots](docs/screenshots.md) · [Architecture](docs/architecture.md)
· [Test results](docs/validation.md) · [Roadmap](docs/roadmap.md)

Screenshots use example data.

Part of [Trading Ecosystem](https://github.com/qinaustin-star/trading-ecosystem).
The catalog export extension and this app's credential-sync extension are
separate components. See [architecture](docs/architecture.md).

[Attribution](docs/attribution.md) · [Security](SECURITY.md)
· [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
