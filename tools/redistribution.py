"""Check the files redistributed with a Windows build before writing its manifest."""
import base64
import hashlib
from importlib import metadata
import json
from pathlib import Path
import re
import sys

TERMS = Path(__file__).resolve().parents[1] / "docs" / "third-party"
LOCAL_RUNTIMES = {"_internal/VCRUNTIME140.dll", "_internal/VCRUNTIME140_1.dll"}
RUNTIME = re.compile(r"^(?:vcruntime|msvcp|concrt|vcomp|ucrtbase|api-ms-win-crt-).*\.dll$", re.I)


def local_runtimes(members):
    """Keep the developer's dist intact, but don't redistribute standalone CRT DLLs."""
    found = {p for p in members if RUNTIME.match(Path(p).name)}
    if found - LOCAL_RUNTIMES:
        raise RuntimeError(f"Unexpected Windows runtime files: {sorted(found - LOCAL_RUNTIMES)}")
    return found


def verified_bytes(dist, entry):
    # Installed wheel RECORD entries have URL-safe, unpadded hashes.
    path = Path(dist.locate_file(entry))
    if not path.is_file() or not entry.hash or entry.hash.mode != "sha256":
        raise RuntimeError(f"Missing or unverifiable dependency file: {entry}")
    data = path.read_bytes()
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    if digest != entry.hash.value:
        raise RuntimeError(f"Dependency file differs from its RECORD: {entry}")
    return data


def verify_sources(package, members, archive_modules, dependencies):
    """Covered libraries must remain ordinary, replaceable source files."""
    for library in dependencies:
        if any(key == library or key.startswith(library + ".") for key in archive_modules):
            raise RuntimeError(f"Frozen copy of external library: {library}")
        dist = metadata.distribution(library)
        entries = {str(item): item for item in dist.files or ()}
        prefix = f"_internal/{library}/"
        shipped = {p.removeprefix("_internal/") for p in members if p.startswith(prefix)}
        required = {library + "/__init__.py"}
        if library == "certifi":
            required.update({"certifi/core.py", "certifi/cacert.pem"})
        if library == "pystray":
            required.update(p for p in entries if p.startswith("pystray/") and p.endswith(".py"))
        if library == "tqdm":
            required.update({"tqdm/std.py", "tqdm/utils.py"})
        if required - shipped:
            raise RuntimeError(f"Missing separate library source: {sorted(required - shipped)}")
        for p in shipped:
            if (p not in entries or p.endswith((".pyc", ".pyd")) or
                    verified_bytes(dist, entries[p]) != (package / "_internal" / p).read_bytes()):
                raise RuntimeError(f"Expected unmodified external library file: {p}")


def reviewed_notices(package, members, directory=TERMS):
    """Match independently sourced license texts to the exact components reviewed."""
    manifest = json.loads((directory / "reviewed.json").read_text(encoding="utf-8"))
    expected = manifest["binaries"] | manifest["javascript"]
    actual = {p for p in members if p.lower().endswith((".dll", ".pyd")) and
              (p.startswith(("_internal/webview/", "_internal/curl_cffi.libs/", "_internal/curl_cffi/")) or
               "libcurl" in p.lower())}
    # Include interpreter DLLs, standard-library extensions and the cffi backend.
    actual.update(p for p in members if p.startswith("_internal/") and p.count("/") == 1
                  and p.lower().endswith((".dll", ".pyd")) and p not in LOCAL_RUNTIMES)
    actual.update(p for p in members if p.startswith("_internal/webview/js/lib/"))
    if actual != set(expected):
        raise RuntimeError(f"Review the changed components: {sorted(actual ^ set(expected))}")
    for name, digest in expected.items():
        if hashlib.sha256((package / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Unreviewed component: {name}")
    required = {"WebView2-LICENSE.txt", "WebView2-NOTICE.txt", "MPL-2.0.txt",
                "pywebview-JavaScript-MIT.txt", "Windows-Python-NOTICES.txt"}
    if any("libcurl" in p.lower() for p in members):
        required.add("curl-impersonate-NOTICES.txt")
    if set(manifest["notices"]) != required:
        raise RuntimeError("Missing or unreviewed third-party notices")
    sections = []
    for name, digest in manifest["notices"].items():
        data = (directory / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError(f"Changed third-party notice: {name}")
        sections.append(f"\n--- {name} ---\n{data.decode('utf-8-sig')}\n")
    return sections


def dependency_notices(lockfile):
    sections = []
    for line in lockfile.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([^\s]+)", line.strip())
        if not match:
            raise RuntimeError("Unpinned entry in release lockfile")
        name, version = match.groups()
        dist = metadata.distribution(name)
        if dist.version != version:
            raise RuntimeError(f"Installed version does not match the lockfile: {name}")
        sections.append(f"\n{'=' * 72}\n{name} {version}\n")
        sections.append(f"Source and files: https://pypi.org/project/{name}/{version}/#files\n")
        if name == "proxy_tools" and version == "0.1.0":
            sections.append(
                "Environment only. The upstream wheel is excluded. Its metadata says MIT,\n"
                "its header references BSD and its license file is missing. This executable\n"
                "uses Limdex's own module property implementation under the project MIT license.\n")
            continue
        info = dist.metadata
        for key in ("License-Expression", "License", "Home-page", "Project-URL"):
            for value in info.get_all(key, []):
                sections.append(f"{key}: {value}\n")
        for value in info.get_all("Classifier", []):
            if value.startswith("License ::"):
                sections.append(value + "\n")
        documents = set()
        for item in sorted(dist.files or (), key=str):
            lower = str(item).lower()
            if not (any(term in item.name.lower() for term in ("license", "licence"))
                    or item.name.lower().startswith(("copying", "notice"))
                    or ".dist-info/licenses/" in lower):
                continue
            data = verified_bytes(dist, item)
            if not data.strip():
                raise RuntimeError(f"Empty dependency notice: {item}")
            sections.append(f"\n--- {item} ---\n{data.decode('utf-8-sig')}\n")
            documents.add(item.name.upper())
        if not documents or (name == "pystray" and not {"COPYING", "COPYING.LGPL"} <= documents):
            raise RuntimeError(f"Missing required license documents for {name}")
    python_license = (Path(sys.base_prefix) / "LICENSE.txt").read_text(encoding="utf-8")
    if "Additional Conditions for this Windows binary build" not in python_license:
        raise RuntimeError("Missing CPython Windows redistribution terms")
    sections.append("\n" + "=" * 72 + "\nCPython\n" + python_license)
    return sections
