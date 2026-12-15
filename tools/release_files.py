"""Package an explicit payload, recording the actual Git revision and hashes."""
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def revision():
    if not (ROOT / ".git").exists() or git("status", "--porcelain", "--untracked-files=all"):
        raise RuntimeError("Prepare a release from a clean Git checkout")
    return {"commit": git("rev-parse", "HEAD"), "tree": git("rev-parse", "HEAD^{tree}")}


def check_path(path):
    if path.is_symlink() or path.is_junction():
        raise RuntimeError(f"Linked package path: {path.name}")


def inventory(folder):
    check_path(folder)
    result = set()
    for path in folder.rglob("*"):
        check_path(path)
        if path.is_file():
            result.add(path.relative_to(folder).as_posix())
    return result


def write_archive(folder, members, output, build, *, local_only=frozenset()):
    """Reject extra files and verify the final ZIP against its input hashes."""
    build = {**build, "python": platform.python_version()}
    expected = set(members) | {"BUILD.json", "SHA256SUMS.txt"}
    for name in ("BUILD.json", "SHA256SUMS.txt"):
        check_path(folder / name)
    actual = inventory(folder)
    if not set(members) <= actual:
        raise RuntimeError("Missing package files")
    if actual - expected:
        raise RuntimeError("Unexpected package files. Use a clean build directory.")
    # Validate the entire install before excluding local build dependencies.
    if not set(local_only) <= set(members):
        raise RuntimeError("Local-only file missing from the validated build")
    expected.difference_update(local_only)
    manifest = folder / "BUILD.json"
    manifest.write_text(json.dumps(build, indent=2) + "\n", encoding="utf-8")
    hashes = {name: sha256(folder / name) for name in sorted(expected - {"SHA256SUMS.txt"})}
    checksums = folder / "SHA256SUMS.txt"
    checksums.write_text("".join(f"{digest}  {name}\n" for name, digest in hashes.items()), encoding="utf-8", newline="\n")
    hashes[checksums.name] = sha256(checksums)
    output.parent.mkdir(exist_ok=True, parents=True)
    check_path(output.parent)
    for suffix in ("", ".sha256", ".build.json"):
        check_path(output.with_name(output.name + suffix))
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(expected):
            archive.write(folder / name, name)
    with zipfile.ZipFile(output) as archive:
        if sorted(archive.namelist()) != sorted(expected):
            raise RuntimeError("Archive member mismatch")
        for name, digest in hashes.items():
            with archive.open(name) as member:
                if hashlib.file_digest(member, "sha256").hexdigest() != digest:
                    raise RuntimeError(f"Archive failed validation: {name}")
    digest = sha256(output)
    output.with_name(output.name + ".sha256").write_text(
        f"{digest}  {output.name}\n", encoding="utf-8", newline="\n")
    record = dict(build, archive=output.name, sha256=digest, files=len(expected), bytes=output.stat().st_size)
    output.with_name(output.name + ".build.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {output.name} at {build['commit']}: {digest}")
