"""Validate desktop payloads against the clean checkout and staged PyInstaller output."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys

from release_env import require_machine
from release_files import ROOT, check_path, git, inventory, revision, sha256

TRADE = (ROOT / "scripts/package_app.py").is_file()
EXE = "UnifiedApp.exe" if TRADE else "RolimonsApp.exe"
NAME = "trade-bot-ecosystem" if TRADE else "rolimons-app"
PRODUCT = "Limdex Trades" if TRADE else "Limdex Market"
BUILD = ROOT / "build"
STAGED = BUILD / ("startup-dist/UnifiedApp" if TRADE else "dist/RolimonsApp")
STAMP = BUILD / "source-revision.json"
NOTICES = {"LICENSE", "README.txt", "ATTRIBUTION.txt", "THIRD_PARTY_NOTICES.txt"}
GENERATED = NOTICES | {"SHA256SUMS.txt", "BUILD.json"}


def start():
    """Ordinary development builds may be dirty. Only clean builds get a stamp."""
    check_path(BUILD)
    BUILD.mkdir(exist_ok=True)
    check_path(STAMP)
    STAMP.unlink(missing_ok=True)
    try:
        source = revision()
    except (OSError, RuntimeError, subprocess.CalledProcessError):
        print("Development build. Use a clean Git checkout for release packaging.")
        return
    STAMP.write_text(json.dumps({"start": source}), encoding="utf-8")


def finish():
    if not STAMP.exists():
        return
    source = revision()
    if source != json.loads(STAMP.read_text(encoding="utf-8")).get("start"):
        raise RuntimeError("Source revision changed during build")
    payload = {name: sha256(STAGED / name) for name in inventory(STAGED)}
    STAMP.write_text(json.dumps({"source": source, "payload": payload}), encoding="utf-8")


def validate_origins(arch):
    """PyInstaller can pick up unrelated DLLs from PATH, even inside a venv."""
    work = BUILD / ("startup-work/UnifiedApp" if TRADE else "work/RolimonsApp")
    table, = ast.literal_eval((work / "COLLECT-00.toc").read_text(encoding="utf-8"))
    approved = (ROOT, Path(sys.prefix), Path(sys.base_prefix), Path(os.environ["SystemRoot"]) / "System32")
    unused = ".x64.dll" if arch == "x86" else ".x86.dll"
    for name, source, kind in table:
        origin = Path(source).resolve()
        if not any(origin.is_relative_to(root.resolve()) for root in approved):
            raise RuntimeError(f"Unapproved {kind} source for {name}")
        if any(x in name.lower() for x in ("opus.dll", "libopus-", ".jar", unused)):
            raise RuntimeError(f"Unneeded library in Windows {arch} package: {name}")


def validate(arch):
    from PyInstaller.archive.readers import CArchiveReader
    from importlib import metadata
    from redistribution import verify_sources

    source = revision()
    validate_origins(arch)
    stamp = json.loads(STAMP.read_text(encoding="utf-8")) if STAMP.is_file() else {}
    if source != stamp.get("source"):
        raise RuntimeError("Source revision changed or was unverified. Rebuild first.")
    package = ROOT / "dist"
    payload = stamp["payload"]
    expected = inventory(STAGED)
    for architecture in ("win-arm64", "win-x64", "win-x86"):
        loader = f"_internal/webview/lib/runtimes/{architecture}/native/WebView2Loader.dll"
        if loader not in expected:
            raise RuntimeError(f"Missing required WebView2 runtime directory: {architecture}")
    if expected != set(payload):
        raise RuntimeError("Staged build contents changed after installation")
    installed = inventory(package)
    require_machine(package / EXE, arch)
    require_machine(package / "_internal/python312.dll", arch)
    additional = {"resources/Values.txt"} if TRADE else set()
    if {p.name for p in package.iterdir()} - GENERATED - {EXE, "_internal"} - ({"resources"} if TRADE else set()):
        raise RuntimeError("Unexpected files in dist. Use a clean build without user data.")
    if not expected <= installed or installed - expected - GENERATED - additional:
        raise RuntimeError("Installed payload differs from staged build. Use a clean checkout.")
    web_files = set(git("ls-files", "webui/static", "webui/templates",
                        "webui/robux_icon.png", "webui/projected_icon.png").splitlines())
    if {p.removeprefix("_internal/") for p in expected if p.startswith("_internal/webui/")} != web_files:
        raise RuntimeError("Build contains missing or untracked UI files")
    for name in sorted(expected):
        file = package / name
        if name != EXE and not name.startswith("_internal/"):
            raise RuntimeError(f"Unexpected build member: {name}")
        if (file.name.lower() in {"config.json", ".env", "host_log.txt", "direct_url.json",
                                 "unified_cred_sync.json", "rolimons_sync.json", "routility-session.json"}
                or file.suffix.lower() in {".log", ".tmp", ".bak", ".sqlite", ".db", ".pfx", ".key"}):
            raise RuntimeError(f"Private build member: {name}")
        if sha256(file) != payload[name] or sha256(STAGED / name) != payload[name]:
            raise RuntimeError(f"Stale installation file: {name}")
        if name.startswith("_internal/webui/") and sha256(file) != sha256(ROOT / name.removeprefix("_internal/")):
            raise RuntimeError(f"UI does not match source: {name}")
    archive = CArchiveReader(str(package / EXE)).open_embedded_archive("PYZ.pyz")
    if any("rolimons_wrapper" in key.lower() or key in {"rolimons", "core.rolimons"}
           or key.startswith(("rolimons.", "core.rolimons.")) for key in archive.toc):
        raise RuntimeError("Unapproved wrapper in executable")
    if TRADE and "core.catalog_prices" not in archive.toc:
        raise RuntimeError("Missing catalog reader")
    compat = archive.extract("proxy_tools")
    own_source = (ROOT / "tools/frozen/proxy_tools.py").read_bytes()
    if compat != compile(own_source, "proxy_tools.py", "exec", dont_inherit=True):
        raise RuntimeError("Unverified module property binding in executable")
    if any(key.startswith("proxy_tools.") for key in archive.toc) or any(
            "proxy_tools" in name.lower() for name in expected):
        raise RuntimeError("Upstream proxy_tools files must not be redistributed")
    verify_sources(package, expected, archive.toc, ("certifi", "tqdm" if TRADE else "pystray"))
    return expected, {
        **source, "product": PRODUCT, "platform": f"Windows {arch}", "executable": EXE,
        "pyinstaller": metadata.version("pyinstaller"), "lock_sha256": sha256(ROOT / "requirements.lock.txt"),
    }


if __name__ == "__main__":
    if sys.argv[1:] == ["start"]:
        start()
    elif sys.argv[1:] == ["finish"]:
        finish()
    else:
        raise SystemExit("Expected start or finish")
