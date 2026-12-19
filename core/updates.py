"""Update packaged Windows apps from signed, published Limdex source releases."""
import base64
import ctypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import threading
from urllib import error, request
from urllib.parse import urlsplit
import zipfile

VERSION = "0.2.1"
REPOSITORY = "limdex-trades"
EXECUTABLE = "UnifiedApp.exe"
ARCHIVE = "trade-bot-ecosystem"
PUBLIC_KEY = bytes.fromhex(
    "4e36bbe3a5c94eb4d43dbcae6d99247360ae26870addd6ed9e27851c06e91b0b"
    "a148e15e60f48d9384bba01cfb06901477978c33817dfc567344e61a7b7611a5"
)
TAG = re.compile(r"v(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})", re.ASCII)
MAX_RESPONSE = 256 * 1024


class UpdateError(Exception):
    """Safe status text suitable for the update dialog."""


@dataclass(frozen=True)
class Release:
    version: str
    commit: str
    notes: str


def _verify(message, signature, public_key=PUBLIC_KEY):
    """BCrypt P-256 verifies raw X,Y public keys and raw R,S signatures."""
    if len(signature) != 64 or len(public_key) != 64 or sys.platform != "win32":
        return False
    bcrypt = ctypes.WinDLL("bcrypt")
    alg, key = ctypes.c_void_p(), ctypes.c_void_p()
    if bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(alg), "ECDSA_P256", None, 0):
        return False
    try:
        blob = b"ECS1" + struct.pack("<I", 32) + public_key
        if bcrypt.BCryptImportKeyPair(alg, None, "ECCPUBLICBLOB", ctypes.byref(key),
                                      blob, len(blob), 0):
            return False
        digest = hashlib.sha256(message).digest()
        return bcrypt.BCryptVerifySignature(key, None, digest, len(digest),
                                            signature, len(signature), 0) == 0
    finally:
        if key.value:
            bcrypt.BCryptDestroyKey(key)
        bcrypt.BCryptCloseAlgorithmProvider(alg, 0)


def parse_release(data):
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise UpdateError("No stable release information is available.")
    tag = data.get("tag_name")
    match = TAG.fullmatch(tag) if isinstance(tag, str) else None
    if not match:
        raise UpdateError("The release version is invalid.")
    if tuple(map(int, match.groups())) <= tuple(map(int, VERSION.split("."))):
        return None
    body = data.get("body")
    notes, _, rest = body.replace("\r\n", "\n").partition("\n\n") if isinstance(body, str) else ("", "", "")
    marker = re.fullmatch(r"<!-- limdex-update-v1 ([0-9a-f]{40}) ([A-Za-z0-9+/]{86}==) -->",
                          rest.partition("\n")[0])
    if not marker or not notes.strip() or len(notes) > 1200:
        raise UpdateError("This release has no valid update signature.")
    commit, encoded = marker.groups()
    message = f"limdex-update-v1\n{REPOSITORY}\n{tag}\n{commit}\n{notes}".encode()
    if not _verify(message, base64.b64decode(encoded, validate=True)):
        raise UpdateError("The release signature could not be verified.")
    return Release(tag[1:], commit, notes)


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def latest():
    url = f"https://api.github.com/repos/qinaustin-star/{REPOSITORY}/releases/latest"
    req = request.Request(url, headers={"User-Agent": "Limdex-Updates", "Accept": "application/vnd.github+json"})
    try:
        with request.build_opener(_NoRedirect).open(req, timeout=12) as response:
            raw = response.read(MAX_RESPONSE + 1)
            if response.status != 200 or len(raw) > MAX_RESPONSE:
                raise UpdateError("Unexpected response from GitHub.")
    except error.HTTPError as exc:
        exc.close()
        if exc.code == 404:
            raise UpdateError("No public release is available yet.") from None
        raise UpdateError("GitHub is unavailable. Try again later.") from None
    return parse_release(json.loads(raw))


def _environment():
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("GIT_", "GITHUB_", "GH_", "GCM_", "PYTHON", "_PYI_", "PIP_", "VIRTUAL_ENV"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_ALLOW_PROTOCOL="https", GIT_NO_REPLACE_OBJECTS="1", GCM_INTERACTIVE="Never",
               PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_CONFIG_FILE=os.devnull,
               PYINSTALLER_RESET_ENVIRONMENT="1", NoDefaultCurrentDirectoryInExePath="1")
    # Never look up tools relative to the application or the downloaded files.
    blocked = {Path.cwd().resolve()}
    if getattr(sys, "frozen", False):
        blocked.update((Path(sys.executable).parent.resolve(), Path(sys._MEIPASS).resolve()))
    folders = (Path(item.strip('"')) for item in os.get_exec_path(env))
    env["PATH"] = os.pathsep.join(str(p) for p in folders if p.is_absolute()
                                  and p.drive.endswith(":") and p.resolve() not in blocked)
    return env


def _tool(name, env):
    return next((str(p) for folder in os.get_exec_path(env)
                 if (p := Path(folder) / name).is_absolute() and p.is_file()), None)


# One build per application. Binding cancellation to this thread keeps the
# subprocess environment free of internal state and isolates concurrent tests.
_build_context = threading.local()


def _cancelled():
    event = getattr(_build_context, "stop", None)
    return event is not None and event.is_set()


def _communicate(process, timeout):
    """Kill the whole Windows toolchain on shutdown or timeout."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    job = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    try:
        if not job or not kernel.AssignProcessToJobObject(job, ctypes.c_void_p(int(process._handle))):
            process.kill()
            process.communicate()
            raise UpdateError("Windows could not isolate this build. Use a manual build.")
        deadline = time.monotonic() + timeout
        while not _cancelled() and time.monotonic() < deadline:
            try:
                return process.communicate(timeout=0.5)[0]
            except subprocess.TimeoutExpired:
                continue
        kernel.TerminateJobObject(job, 1)
        process.communicate()
        raise UpdateError("Update cancelled." if _cancelled() else "The update timed out. Try again later.")
    finally:
        if job:
            kernel.CloseHandle(job)


def _run(args, folder, env, timeout=600):
    if _cancelled():
        raise UpdateError("Update cancelled.")
    # The child must load system libraries, not the running PyInstaller bundle.
    reset = getattr(sys, "frozen", False) and sys.platform == "win32"
    if reset:
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        process = subprocess.Popen(args, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    finally:
        if reset:
            ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)
    output = _communicate(process, timeout)
    if process.returncode:
        raise UpdateError("The source build failed. Check your connection, disk space and build tools.")
    return output.strip()


def build_release(release, folder, arch):
    """Build the exact signed tag with the same target-specific steps as Downloads."""
    env = _environment()
    git, python = (_tool(tool, env) for tool in ("git.exe", "python.exe"))
    if not git or not python or "windowsapps" in Path(python).parent.name.lower():
        raise UpdateError("Install Git and Python 3.12, then restart the app.")
    if _run([python, "-I", "-c", "import sys; print(sys.version_info[:2])"], folder, env) != b"(3, 12)":
        raise UpdateError("Use Python 3.12 on PATH, then restart the app.")
    url = f"https://github.com/qinaustin-star/{REPOSITORY}.git"
    _run([git, "init", "-q", "--template=", "."], folder, env)
    _run([git, "-c", "http.followRedirects=false", "fetch", "--depth=1", "--no-tags",
          url, "refs/tags/v" + release.version], folder, env, 120)
    if _run([git, "rev-parse", "--verify", "FETCH_HEAD^{commit}"], folder, env) != release.commit.encode():
        raise UpdateError("The downloaded source does not match the signed release.")
    _run([git, "checkout", "-q", "--detach", release.commit], folder, env)
    _run([python, "-I", "tools/release_env.py", "--arch", arch], folder, env)
    scripts = folder / ".venv/Scripts"
    env["PATH"] = str(scripts) + os.pathsep + env["PATH"]
    python = str(scripts / "python.exe")
    if REPOSITORY == "limdex-market" and arch == "x86":
        _run([python, "-I", "tools/build_curl_x86.py"], folder, env)
    _run([python, "-m", "pip", "install", "-r", "requirements.lock.txt"], folder, env)
    _run([python, "-m", "pip", "check"], folder, env)
    _run([str(Path(env["SYSTEMROOT"]) / "System32/cmd.exe"), "/d", "/c", r".\build.bat"], folder, env)
    _run([python, "tools/prepare_release.py", "--exe", EXECUTABLE, "--arch", arch], folder, env)
    return folder / "build/release" / f"{ARCHIVE}-windows-{arch}.zip"


def _hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stage_package(package, release, arch, stage):
    record = json.loads(package.with_name(package.name + ".build.json").read_bytes())
    if _hash(package) != record["sha256"] or record["archive"] != package.name:
        raise UpdateError("Package checksum failed.")
    with zipfile.ZipFile(package) as archive:
        seen = set()
        for item in archive.infolist():
            name = item.filename
            parts = name.split("/")
            if (name != item.orig_filename or name.casefold() in seen or any(p in ("", ".", "..") or p.endswith((".", " "))
                                               or Path(p).is_reserved() for p in parts)
                    or any(c in name for c in '\\:<>|?*"') or item.is_dir()):
                raise UpdateError("Unexpected archive path.")
            seen.add(name.casefold())
        meta = json.loads(archive.read("BUILD.json"))
        if any(info.get("commit") != release.commit or info.get("executable") != EXECUTABLE or
               info.get("platform") != "Windows " + arch or info.get("version") != release.version
               for info in (record, meta)):
            raise UpdateError("The build does not match this application.")
        archive.extractall(stage)
    return _hash(stage / "SHA256SUMS.txt")


def prepare(root, release):
    arch = "x64" if struct.calcsize("P") == 8 else "x86"
    with tempfile.TemporaryDirectory(prefix="ldx-", ignore_cleanup_errors=True) as work:
        package = build_release(release, Path(work), arch)
        stage = Path(tempfile.mkdtemp(prefix=".limdex-update-", dir=root.parent))
        try:
            return stage, stage_package(package, release, arch, stage)
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            raise


def _unsigned_executable(path):
    """Permit local rebuilds only for a known PE layout with an empty certificate table.

    This checks for embedded signature data, not the publisher or its trust.
    Unknown or unreadable files must take the manual update path.
    """
    try:
        with path.open("rb") as stream:
            dos = stream.read(64)
            if dos[:2] != b"MZ":
                return False
            offset, = struct.unpack_from("<I", dos, 60)
            if offset < 64:
                return False
            stream.seek(offset)
            header = stream.read(24)
            if header[:4] != b"PE\0\0":
                return False
            machine, size = struct.unpack_from("<H14xH", header, 4)
            optional = stream.read(size)
            magic, = struct.unpack_from("<H", optional)
            # IMAGE_OPTIONAL_HEADER32 / 64 followed by 16 data directories.
            directory = {(0x14C, 0x10B): 96, (0x8664, 0x20B): 112}.get((machine, magic))
            if not directory or len(optional) != size or size != directory + 16 * 8:
                return False
            count, = struct.unpack_from("<I", optional, directory - 4)
            certificate = struct.unpack_from("<II", optional, directory + 4 * 8)
            return count == 16 and certificate == (0, 0)
    except (OSError, struct.error, OverflowError):
        return False


class Updater:
    """Expose status and three parameterless actions to the local desktop UI."""

    def __init__(self, busy, window, port, *, enabled):
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._window = window
        self._busy = busy
        self._origin = f"http://127.0.0.1:{port}"
        self._root = Path(sys.executable).parent
        self._release = self._staged = None
        self._state, self._error = "idle", ""
        self._handoff = False
        # A pinned review launcher verifies an immutable package on every start.
        self._enabled = enabled and os.environ.get("LIMDEX_PINNED_BUILD") != "1"

    def open(self):
        if self._enabled:
            self.check()
            threading.Thread(target=self._periodic, daemon=True).start()

    def _periodic(self):
        while not self._stop.wait(12 * 60 * 60):
            self.check()

    def close(self):
        self._stop.set()
        with self._lock:
            if self._staged and not self._handoff:
                shutil.rmtree(self._staged[0], ignore_errors=True)
                self._staged = None

    def status(self):
        with self._lock:
            release = self._release
            return dict(state=self._state, current=VERSION, error=self._error,
                        version=release.version if release else "", notes=release.notes if release else "")

    def _local(self):
        if not self._enabled or self._stop.is_set():
            return False
        try:
            url = urlsplit(self._window.get_current_url())
            return f"{url.scheme}://{url.netloc}" == self._origin and url.path in ("", "/")
        except Exception:
            return False

    def check(self):
        with self._lock:
            if self._enabled and not self._stop.is_set() and self._state not in ("checking", "building", "ready"):
                self._state, self._error = "checking", ""
                threading.Thread(target=self._discover, daemon=True).start()
            return self.status()

    def _discover(self):
        try:
            release = latest()
            message = ""
        except Exception as exc:
            release = None
            message = str(exc) if isinstance(exc, UpdateError) else "Could not check GitHub. Try again later."
        with self._lock:
            self._release, self._error = release, message
            self._state = "error" if message else "available" if release else "current"
            if release:
                self._allow_rebuild()

    def _allow_rebuild(self):
        # The builder produces unsigned binaries, even for signed release notes.
        program = self._root / EXECUTABLE
        if (not getattr(sys, "frozen", False) or Path(sys.executable) == program) and _unsigned_executable(program):
            return True
        self._state, self._error = "manual", ""
        return False

    def start(self):
        if self._local():
            with self._lock:
                if self._release and self._state in ("available", "error") and self._allow_rebuild():
                    self._state, self._error = "building", ""
                    # Let cancellation close child processes and clean temporary files before exit.
                    threading.Thread(target=self._build, daemon=False).start()
        return self.status()

    def _build(self):
        _build_context.stop = self._stop
        try:
            stage = prepare(self._root, self._release)
        except Exception as exc:
            with self._lock:
                self._state = "error"
                self._error = str(exc) if isinstance(exc, UpdateError) else "Update failed. Your installation is unchanged."
            return
        finally:
            del _build_context.stop
        with self._lock:
            if self._stop.is_set():
                shutil.rmtree(stage[0], ignore_errors=True)
                return
            self._state, self._staged = "ready", stage

    def restart(self):
        from core.update_swap import launch_swap
        if not self._local():
            return self.status()
        with self._lock:
            if self._state != "ready" or self._handoff or not self._staged:
                return self.status()
            if not self._allow_rebuild():
                return self.status()
            worker = None
            try:
                if self._busy():
                    self._error = "Stop active tasks before restarting."
                    return self.status()
                stage, digest = self._staged
                worker = launch_swap(self._root, stage, EXECUTABLE, digest, os.getpid())
                # A job may have started while the helper checked the staged files.
                if self._busy():
                    worker.terminate()
                    worker.wait()
                    self._error = "Stop active tasks before restarting."
                    return self.status()
            except Exception:
                if worker is not None and worker.poll() is None:
                    worker.terminate()
                    worker.wait()
                self._error = "Could not start the installer. Reopen the app and try again."
                return self.status()
            self._handoff, self._error = True, ""
        try:
            self._window.destroy()
        except Exception:
            worker.terminate()
            worker.wait()
            with self._lock:
                self._handoff = False
                self._error = "The app could not close. Save your work and retry."
        return self.status()
