# Offline examples

These captures use the current interface and fictional data. Browser requests go to in-memory fixtures. No sign-in, trade, ad, message or native session transfer is needed.

## Compare proposals

![Compare proposals](screenshots/review.png)

## Find the copy by serial

![Find the copy by serial](screenshots/all-copies.png)

## Exclude one copy

![Exclude one copy](screenshots/owned-copies.png)

## Inspect matches before sending

![Inspect matches before sending](screenshots/prepared-matches.png)

## Search the prepared list

![Search the prepared list](screenshots/filtered-matches.png)

## Reproduce

In a clean checkout, install the packages in `requirements-dev.txt`. Run `python -m playwright install chromium` and `python tools/capture_screenshots.py`. The script renders a disposable copy and records the PNG digests in [the screenshot manifest](screenshots/manifest.json).
