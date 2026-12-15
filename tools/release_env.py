"""Create a fresh Windows release environment without changing installed Python."""
import argparse
import hashlib
from pathlib import Path
import ssl
import struct
import subprocess
import sys
import tarfile
from tempfile import TemporaryFile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
# Keep both interpreters at the same Python, OpenSSL and license revisions.
ARCHIVES = {
    "x64": ("x86_64", "f9dad5bbd14035202bf9598e2032ac15d3036b6ab3e1acaaa13d3f9986168b82"),
    "x86": ("i686", "8bac51ff79edc1a372c949a2cdedfa9cc936573c373c0abc59bb67b6232da373"),
}


def unpack(source, target, arch="x64"):
    """Check the entire archive before extracting or running any part of it."""
    with TemporaryFile() as verified:
        digest = hashlib.sha256()
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
            verified.write(chunk)
        if digest.hexdigest() != ARCHIVES[arch][1]:
            raise ValueError("Python archive checksum mismatch")
        verified.seek(0)
        with tarfile.open(fileobj=verified, mode="r:gz") as archive:
            for item in archive:
                if not (item.isfile() or item.isdir()) or not item.name.startswith("python/"):
                    raise ValueError("Unexpected Python archive member")
            target.mkdir(parents=True)
            archive.extractall(target, filter="data")


def require_machine(path, arch):
    """Verify a native executable's PE machine. Managed DLLs have separate hash pins."""
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise RuntimeError(f"Invalid DOS header in {path.name}")
        stream.seek(int.from_bytes(header[60:], "little"))
        expected = b"PE\0\0" + {"x86": b"\x4c\x01", "x64": b"\x64\x86"}[arch]
        if stream.read(6) != expected:
            raise RuntimeError(f"Expected Windows {arch} executable in {path.name}")


def runtime_metadata(arch="x64"):
    """Bind the release manifest to the reviewed Windows interpreter."""
    if sys.version_info[:3] != (3, 12, 16) or not ssl.OPENSSL_VERSION.startswith("OpenSSL 3.5.10 "):
        raise RuntimeError("Create the release environment with python -I tools/release_env.py")
    license_file = Path(sys.base_prefix) / "LICENSE.txt"
    digest = hashlib.sha256(license_file.read_bytes()).hexdigest()
    if digest != "886a0ead2d89030ee62dbff52b04e47ab91998341295bb9c56fb952b4e081c7a":
        raise RuntimeError("Unreviewed Windows Python license")
    # WOW64 can report the x64 host via platform.machine() for a 32-bit process.
    if sys.platform != "win32" or struct.calcsize("P") != {"x86": 4, "x64": 8}[arch]:
        raise RuntimeError(f"Activate the Windows {arch} release environment")
    require_machine(Path(sys.executable), arch)
    return {"python_archive_sha256": ARCHIVES[arch][1], "python_license_sha256": digest,
            "openssl": ssl.OPENSSL_VERSION}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arch", choices=ARCHIVES, default="x64", help="Windows package architecture")
    parser.add_argument("--archive", type=Path, help="Use a cached copy of the pinned archive")
    args = parser.parse_args()
    runtime = ROOT / "build" / "release-python"
    env = ROOT / ".venv"
    if any(p.is_symlink() or p.is_junction() for p in (runtime.parent, runtime, env)):
        raise SystemExit("Use a clean checkout without linked build directories.")
    if runtime.exists() or env.exists():
        raise SystemExit("Use a fresh checkout without build/release-python or .venv.")
    target, _ = ARCHIVES[args.arch]
    url = ("https://github.com/astral-sh/python-build-standalone/releases/download/20261211/"
           f"cpython-3.12.16%2B20261211-{target}-pc-windows-msvc-install_only.tar.gz")
    with (args.archive.open("rb") if args.archive else urllib.request.urlopen(url, timeout=90)) as source:
        unpack(source, runtime, args.arch)
    python = runtime / "python" / "python.exe"
    require_machine(python, args.arch)
    subprocess.run([python, "-I", "-m", "venv", env], check=True)
    venv_python = env / "Scripts/python.exe"
    require_machine(venv_python, args.arch)
    subprocess.run([venv_python, "-I", "-c",
                    "import ssl, struct, sys; print(sys.version, struct.calcsize('P') * 8, ssl.OPENSSL_VERSION)"],
                   check=True)


if __name__ == "__main__":
    main()
