"""Create a fresh Windows release environment without changing installed Python."""
import argparse
import hashlib
from pathlib import Path
import ssl
import subprocess
import sys
import tarfile
from tempfile import TemporaryFile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_URL = (
    "https://github.com/astral-sh/python-build-standalone/releases/download/20261211/"
    "cpython-3.12.16%2B20261211-x86_64-pc-windows-msvc-install_only.tar.gz"
)
ARCHIVE_SHA256 = "f9dad5bbd14035202bf9598e2032ac15d3036b6ab3e1acaaa13d3f9986168b82"


def unpack(source, target):
    """Check the entire archive before extracting or running any part of it."""
    with TemporaryFile() as verified:
        digest = hashlib.sha256()
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
            verified.write(chunk)
        if digest.hexdigest() != ARCHIVE_SHA256:
            raise ValueError("Python archive checksum mismatch")
        verified.seek(0)
        with tarfile.open(fileobj=verified, mode="r:gz") as archive:
            for item in archive:
                if not (item.isfile() or item.isdir()) or not item.name.startswith("python/"):
                    raise ValueError("Unexpected Python archive member")
            target.mkdir(parents=True)
            archive.extractall(target, filter="data")


def runtime_metadata():
    """Bind the release manifest to the reviewed Windows interpreter."""
    if sys.version_info[:3] != (3, 12, 16) or not ssl.OPENSSL_VERSION.startswith("OpenSSL 3.5.10 "):
        raise RuntimeError("Create the release environment with python -I tools/release_env.py")
    license_file = Path(sys.base_prefix) / "LICENSE.txt"
    digest = hashlib.sha256(license_file.read_bytes()).hexdigest()
    if digest != "886a0ead2d89030ee62dbff52b04e47ab91998341295bb9c56fb952b4e081c7a":
        raise RuntimeError("Unreviewed Windows Python license")
    return {"python_archive_sha256": ARCHIVE_SHA256, "python_license_sha256": digest,
            "openssl": ssl.OPENSSL_VERSION}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Use a cached copy of the pinned archive")
    args = parser.parse_args()
    runtime = ROOT / "build" / "release-python"
    env = ROOT / ".venv"
    if any(p.is_symlink() or p.is_junction() for p in (runtime.parent, runtime, env)):
        raise SystemExit("Use a clean checkout without linked build directories.")
    if runtime.exists() or env.exists():
        raise SystemExit("Use a fresh checkout without build/release-python or .venv.")
    with (args.archive.open("rb") if args.archive else urllib.request.urlopen(ARCHIVE_URL, timeout=90)) as source:
        unpack(source, runtime)
    python = runtime / "python" / "python.exe"
    subprocess.run([python, "-I", "-m", "venv", env], check=True)
    subprocess.run([env / "Scripts/python.exe", "-I", "-c",
                    "import ssl,sys; print(sys.version, ssl.OPENSSL_VERSION)"], check=True)


if __name__ == "__main__":
    main()
