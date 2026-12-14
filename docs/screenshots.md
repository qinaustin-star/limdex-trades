# Screenshot gallery

Captured **December 14, 2026**, from the app's templates, CSS and
JavaScript in headless Chromium. Screenshots use offline example data.

All accounts, item IDs, matches, prices and progress shown are synthetic.
External browser requests are intercepted or aborted. No trading, posting or
Discord action is performed. No credentials are loaded. Fixture artwork is
placeholder imagery; provider logos/badges keep their existing attribution.

## Review generated proposals

![Review generated proposals with example data](screenshots/review.png)

## Inspect prepared candidate matches before sending

![Inspect prepared candidate matches before sending with example data](screenshots/prepared-matches.png)

## Inspect owned copies and serial numbers

![Inspect owned copies and serial numbers with example data](screenshots/owned-copies.png)

## Reproduce

Install `requirements-dev.txt` and Playwright Chromium in a desktop repository.
For the extension, install Python, Pillow and Playwright separately; its runtime
does not need Python packages. Run `python tools/capture_screenshots.py`.
The script uses the existing offline UI fixtures (or mocked Chrome APIs),
works from a disposable copy and writes PNGs to `docs/screenshots/`.

