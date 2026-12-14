# RoUtility item and currency icons

## Permission

The original permission recorded on 2026-11-09 covered a personal project.
On 2026-12-14 the maintainer confirmed permission to use this artwork in
Limdex. The project’s MIT license does not cover these images or grant
permission to reuse them separately.

## Sources and transformations

- Original source vectors: `https://routility.io/assets/navicons-Cj3Qnndx.js`, retrieved 2026-11-09. The source definitions are the `projected`, `hyped`, `gem`, `hold`, and `robux` entries in its `navicons` icon table. Source-file SHA-256: `9a35d256f5b80c77a7c37440e65b294dd51886f1aa17dbee2bcd26677ae139ca`.
- Projected artwork refreshed 2026-11-13 from the exact `projected` definition at `https://routility.io/assets/navicons-DcNK1ZNl.js` (UTF-8 bundle, trimmed trailing whitespace, SHA-256 `5c5603c318cb1f605b3dbc08b6ce60aba7b6d0bd2011f07ced6ee305bb3cf4cc`). This restores the transparent exclamation cutouts missing from the previous raster. Only the mask ID is made unique; the paths/mask are not redrawn. It uses Routility's dark-theme projected color, `#f59e0b`.
- Routility's live badge renderer at `https://routility.io/assets/kit-Bt-4G4Gc.js`, checked 2026-11-13, uses these shared SVG definitions for projected/hyped/gem/hold and `/img/iflags/hoarded.png` for hoarded. An offline Chromium comparison confirmed identical alpha silhouettes for our hyped, rare, hold, and Robux rasters against the current definitions; those assets were not replaced.
- Hoarded source image: `https://routility.io/img/iflags/hoarded.png`, retrieved 2026-11-09. Source-file SHA-256: `220c2de843e60c39d7be05ab545edae5c42b5e6c3e9d46272302a5def1d231a8`.
- The six SVG symbols were extracted without executing the downloaded bundle, assigned the corresponding Routility palette colors (hold uses neutral `#7a8591` for light/dark contrast), and rasterized at 64×64 with a transparent 8px edge using local headless Chromium. The hoarded PNG was resized to 48×48 with Pillow/Lanczos and centered in a transparent 64×64 canvas.
- `ultra-rare.png` uses the exact same gem path as `rare.png`, colored gold `#f6c945` with a soft Gaussian SVG glow (`stdDeviation="1.2"`) inside the padded canvas. `rare.png` uses the gem's blue `#4fb6ff` treatment.
- All distributed files are PNG RGBA, 64×64. Output SHA-256:

| File | SHA-256 |
| --- | --- |
| `projected.png` | `25488942db95e7d9a9652e720d62dc1c9b79e28008744debc14cf92d7f27d317` |
| `hyped.png` | `5aabccff157e53b4be8750509bc10c300d650d3cc7d30dd05f7b7499361abe78` |
| `hoarded.png` | `edf3af244b3e87ee101d98ddb6fd1e5ffbc3362e8db039191d512323c6cc282f` |
| `rare.png` | `64db9f4afccb634409106ed455c2b8338ab65e202ef6ae81741b3c9078f4c3f2` |
| `ultra-rare.png` | `4b11055b76a2b5b0f5eb0323e09a16fbd5b32698b490bff64657c516d0842968` |
| `hold.png` | `bceffd8b20218fba1843fcff830e29deb6005de5189acac1e410a1a9d877add7` |
| `robux.png` | `3a55addceef7e116a946f8ce2616eea5d7b9eabf1c0e8d7588e7ac1b7f35a6e2` |

The Robux and hold images are status/currency art, not item badges. Item flags supported by the browser renderer are limited to `projected`, `hyped`, `hoarded`, `rare`, and `ultra-rare`.

All PNG backgrounds and outer edges are transparent. The queue/user-preview thumbnail style must target `.uitem > img`, not every descendant image: otherwise it adds a card-colored tile and border behind the transparent badges and currency icons.

The optional Limdex drawings produced by tools/draw_badges.py are
separate project artwork. The command writes to build/limdex-artwork/
and leaves the bundled icons in place.
