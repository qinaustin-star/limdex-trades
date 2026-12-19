"""Exercise the native replacement using synthetic folders and no real app."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import uuid

from core import update_swap
from core.single_instance import acquire
from tests.test_single_instance import release


def snapshot(path):
    return {p.relative_to(path).as_posix(): p.read_bytes() for p in path.rglob("*") if p.is_file()}


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def fake_package(path, exe, value):
    names = [exe, "_internal/runtime.dll", "_internal/directory with space/UI.txt",
             "README.txt", "LICENSE", "ATTRIBUTION.txt", "THIRD_PARTY_NOTICES.txt", "BUILD.json"]
    if exe == "UnifiedApp.exe":
        names.append("resources/Values.txt")
    for name in names:
        target = path / name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(value + name.encode())
    return write_sums(path)


def write_sums(path):
    sums = "".join(f"{checksum(data)}  {name}\n" for name, data in sorted(snapshot(path).items())
                   if name != "SHA256SUMS.txt").encode()
    (path / "SHA256SUMS.txt").write_bytes(sums)
    return checksum(sums)


@unittest.skipUnless(os.name == "nt", "Windows installer")
class SwapTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="swap user's [copy] & $test ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.guard = rf"Local\UnifiedApps.TestSwap.{uuid.uuid4().hex}"
        self.root = self.base / "Installed app"
        self.staged = self.base / "Staged build"
        self.exe = "UnifiedApp.exe"
        self.prepare()

    def prepare(self):
        fake_package(self.root, self.exe, b"old")
        self.digest = fake_package(self.staged, self.exe, b"new")
        (self.root / "data").mkdir(exist_ok=True)
        (self.root / "data/Values.txt").write_bytes(b"saved tiers")
        (self.root / "app.log").write_bytes(b"old notes")
        if self.exe == "UnifiedApp.exe":
            (self.root / "resources/custom.txt").write_bytes(b"custom")
        self.before = snapshot(self.root)

    def invoke(self, succeed=True, *, setup="", restart="[Console]::WriteLine('restart')"):
        # Keep the real verifier, file moves, rollback and mutex. Exclude the
        # production entry point and replace the only app launch with a stub.
        program, split, _ = update_swap._SWAP.partition("$ready = $false")
        self.assertTrue(split)
        program += "\n$mutexName = $env:SWAP_TEST_MUTEX\n"
        program += "function Start-Limdex { " + restart + " }\n"
        program += setup + "\nInvoke-Swap\n"
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        env = dict(os.environ, LIMDEX_SWAP_ROOT=str(self.root), LIMDEX_SWAP_STAGE=str(self.staged),
                   LIMDEX_SWAP_EXE=self.exe, LIMDEX_SWAP_SHA256=self.digest, SWAP_TEST_MUTEX=self.guard)
        result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", program],
                                env=env, cwd=self.base, capture_output=True, timeout=30)
        if succeed:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), b"restart")
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(b"restart", result.stdout)
            self.assertEqual(snapshot(self.root), self.before)
        return result

    def check_upgrade(self):
        new = snapshot(self.staged)
        self.invoke()
        self.assertEqual(snapshot(self.root), self.before | new)
        backup, = self.base.glob("Limdex-recovery-*")
        self.assertEqual(snapshot(backup), {k: self.before[k] for k in new})
        self.assertFalse(snapshot(self.staged))

    def test_trades_preserves_user_tiers_and_other_resources(self):
        self.check_upgrade()

    def test_market_preserves_data_and_logs(self):
        self.exe = "RolimonsApp.exe"
        self.root = self.base / "Market"
        self.staged = self.base / "Next Market"
        self.prepare()
        self.check_upgrade()

    def test_rejects_different_executable_after_exit(self):
        self.invoke(False, setup="$installedDigest = '0' * 64")

    def test_rejects_modified_runtime(self):
        (self.staged / "_internal/runtime.dll").write_bytes(b"tampered")
        self.invoke(False)

    def test_rejects_rewritten_checksums(self):
        (self.staged / "_internal/runtime.dll").write_bytes(b"tampered")
        write_sums(self.staged)
        self.invoke(False)

    def test_rejects_even_listed_private_directory(self):
        (self.staged / "data").mkdir()
        (self.staged / "data/Values.txt").write_bytes(b"extra")
        self.digest = write_sums(self.staged)
        self.invoke(False)

    def test_rejects_unlisted_file_inside_runtime(self):
        (self.staged / "_internal/extra.dll").write_bytes(b"extra")
        self.invoke(False)

    def test_rejects_missing_file(self):
        (self.staged / "_internal/runtime.dll").unlink()
        self.invoke(False)

    def test_rejects_junction(self):
        path = self.staged / "_internal/directory with space"
        target = self.base / "outside"
        path.rename(target)
        import _winapi
        _winapi.CreateJunction(str(target), str(path))
        self.assertTrue(path.is_junction())
        self.invoke(False)
        self.assertEqual((target / "UI.txt").read_bytes(), b"new_internal/directory with space/UI.txt")

    def test_rejects_installed_junction_before_moving_files(self):
        import _winapi
        path = self.root / "_internal/directory with space"
        target = self.base / "outside"
        path.rename(target)
        _winapi.CreateJunction(str(target), str(path))
        self.before = snapshot(self.root)
        self.invoke(False)
        self.assertFalse(list(self.base.glob("Limdex-recovery-*")))

    def test_restore_after_mid_swap_sharing_violation(self):
        staged = snapshot(self.staged)
        self.invoke(False, setup="$hold = [IO.File]::Open([IO.Path]::Combine($root, 'LICENSE'), 'Open')")
        self.assertEqual(snapshot(self.staged), staged)
        backup, = self.base.glob("Limdex-recovery-*")
        self.assertFalse(snapshot(backup))

    def test_failed_launch_restores_every_file(self):
        staged = snapshot(self.staged)
        self.invoke(False, restart="throw 'simulated startup failure'")
        self.assertEqual(snapshot(self.staged), staged)
        backup, = self.base.glob("Limdex-recovery-*")
        self.assertFalse(snapshot(backup))

    def test_racing_app_prevents_swap(self):
        owner = acquire(self.guard)
        self.assertIsNotNone(owner)
        self.addCleanup(release, owner)
        self.invoke(False)
        self.assertFalse(list(self.base.glob("Limdex-recovery-*")))

    def test_native_handoff_waits_for_owner_exit(self):
        # Use a disposable owner process and stub only the app startup. A
        # separate test mutex leaves any actual desktop instance alone.
        program = update_swap._SWAP.replace(
            "$ready = $false", """
$mutexName = $env:SWAP_TEST_MUTEX
function Start-Limdex {
    [IO.File]::WriteAllText([IO.Path]::Combine($root, 'started'), 'yes')
}
$ready = $false""")
        program = program.replace("if ($ready) {", "if ($false) {")
        with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                              stdin=subprocess.PIPE) as owner:
            try:
                with mock.patch.object(sys, "executable", str(self.root / self.exe)), \
                        mock.patch.object(update_swap, "_SWAP", program), \
                        mock.patch.dict(os.environ, SWAP_TEST_MUTEX=self.guard), \
                        mock.patch.object(os, "getpid", return_value=owner.pid):
                    worker = update_swap.launch_swap(
                        self.root, self.staged, self.exe, self.digest, owner.pid)
                self.assertIsNone(worker.poll())
                self.assertEqual(snapshot(self.root), self.before)
            finally:
                owner.stdin.close()
        self.assertEqual(worker.wait(timeout=30), 0)
        self.assertFalse(self.staged.exists())
        self.assertEqual((self.root / "started").read_bytes(), b"yes")
        self.assertEqual((self.root / self.exe).read_bytes(), b"newUnifiedApp.exe")

    def test_rejects_wrong_process_or_folder_without_starting(self):
        with mock.patch.object(sys, "executable", str(self.root / self.exe)), \
                mock.patch.object(subprocess, "Popen") as start:
            for folder, exe, digest, pid in (
                (self.root, self.exe, self.digest, os.getpid()),
                (self.root / "data", self.exe, self.digest, os.getpid()),
                (self.staged, "../other.exe", self.digest, os.getpid()),
                (self.staged, self.exe, "0" * 32, os.getpid()),
                (self.staged, self.exe, self.digest, 0),
            ):
                with self.assertRaises(ValueError):
                    update_swap.launch_swap(self.root, folder, exe, digest, pid)
            start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
