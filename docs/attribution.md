# Attribution

Third-party code keeps its own licenses. The release ZIP includes the complete
notices in `THIRD_PARTY_NOTICES.txt`. Read the CPython Windows conditions
before use. Anyone distributing a build must obtain agreement to the required
Microsoft protections from recipients and pass those conditions on.

The release uses [Astral’s Windows build of Python 3.12.16](https://github.com/astral-sh/python-build-standalone/releases/tag/20261211).
Open `THIRD_PARTY_NOTICES.txt` in the ZIP. Search for `Windows Python runtime`
to find the library terms, including OpenSSL 3.5.10. Search for `CPython`
to find the interpreter license. The source tree also includes
`docs/third-party/Windows-Python-NOTICES.txt`.

Use the ZIP produced by `tools/prepare_release.py`. Retain its licenses,
notices and library files. Install WebView2 and the matching Visual C++
runtime (x64 or x86) separately from Microsoft. The WebView2 SDK files use the BSD 3-Clause license.
The frozen app uses Limdex’s own module property implementation. The upstream
`proxy_tools` package is a source environment dependency and is excluded
from the ZIP because its terms conflict.

The unmodified certifi and tqdm files are available in `_internal/certifi`
and `_internal/tqdm`. Their MPL 2.0 and applicable MIT terms permit
modification and redistribution under the included conditions.

Limdex uses the bundled RoUtility item and currency icons with permission.
The Rolimon’s and RoUtility marks identify the selected data source.
The project’s MIT license grants no rights to third-party icons, provider
marks, catalog imagery or trade tags. The source repository documents
the icons in `webui/static/item-badges/README.md`.

No affiliation with or endorsement by
Roblox, Rolimons, RoUtility, Adurite or Discord is implied.

Earlier private versions included code adapted from
[efenatuyo/rolimons-wrapper](https://github.com/efenatuyo/rolimons-wrapper).
Limdex now uses its own catalog price reader. The project’s MIT license
does not cover the historical wrapper. The cleaned history and current
package omit the wrapper source.
