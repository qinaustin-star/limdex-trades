"""Isolated update tests. No live release, network, compiler or shutdown."""
import base64
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from core import updates as u


def stable(tag="v2.10.3"):
    return dict(draft=False, prerelease=False, tag_name=tag,
                body="Review the new controls.\r\n\r\n<!-- limdex-update-v1 " +
                     "e" * 40 + " " + base64.b64encode(bytes(64)).decode() + " -->")


def image(x64=True, certificate=(0, 0)):
    directory = 112 if x64 else 96
    size = directory + 16 * 8
    pe = bytearray(88 + size)
    u.struct.pack_into("<2s58xI4sH14xH2xH", pe, 0, b"MZ", 64, b"PE", 0x8664 if x64 else 0x14C,
                       size, 0x20B if x64 else 0x10B)
    u.struct.pack_into("<I32xII", pe, 88 + directory - 4, 16, *certificate)
    return pe


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tempdir = Path(self.temp.name)
        self.window = Mock()
        self.window.get_current_url.return_value = "http://127.0.0.1:5100/"
        self.busy = Mock(return_value=False)
        self.app = u.Updater(self.busy, self.window, 5100, enabled=True)
        self.app._root = self.tempdir
        self.exe = self.tempdir / u.EXECUTABLE
        self.exe.write_bytes(image())
        self.release = u.Release("2.10.3", "e"*40, "Review the new controls.")

    def test_ignores_old_equal_ambiguous_and_prerelease(self):
        self.assertIsNone(u.parse_release(stable("v"+u.VERSION)))
        self.assertIsNone(u.parse_release(stable("v0.0.0")))
        for item in (None, {}, stable("v04.2.8"), stable("v4.2.8-alpha"),
                     stable("v1.2.3 & dir"), dict(stable(), prerelease=True), dict(stable(), draft=True)):
            with self.assertRaises(u.UpdateError):
                u.parse_release(item)

    def test_embedded_certificate_and_unknown_headers_require_manual_updates(self):
        for x64 in (True, False):
            self.exe.write_bytes(image(x64))
            self.assertTrue(u._unsigned_executable(self.exe))
            for data in (image(x64, (400, 64)), image(x64, (0, 64)), image(x64, (400, 0)),
                         image(x64)[:-1], b"MZ", bytes(400)):
                self.exe.write_bytes(data)
                self.assertFalse(u._unsigned_executable(self.exe))
        self.exe.unlink()
        self.assertFalse(u._unsigned_executable(self.exe))

    def test_manual_updates_retain_release_notes_without_build_or_restart(self):
        self.exe.write_bytes(image(certificate=(512, 80)))
        with patch.object(u, "latest", return_value=self.release), patch.object(u.threading, "Thread") as thread:
            self.app._discover()
            self.assertEqual(self.app.status()["notes"], self.release.notes)
            self.assertEqual(self.app.status()["state"], "manual")
            self.app.start()
            self.app.restart()
            thread.assert_not_called()
            self.window.destroy.assert_not_called()

    def test_recheck_before_build_and_handoff(self):
        with patch.object(u, "latest", return_value=self.release), patch.object(u.threading, "Thread") as thread:
            self.app._discover()
            self.exe.unlink()
            self.assertEqual(self.app.start()["state"], "manual")
            thread.assert_not_called()
        with patch.object(u, "prepare", return_value=(self.tempdir / "stage", "a"*64)):
            self.app._build()
        with patch("core.update_swap.launch_swap") as swap:
            self.assertEqual(self.app.restart()["state"], "manual")
            swap.assert_not_called()
            self.window.destroy.assert_not_called()

    def test_pinned_build_stays_on_the_verified_revision(self):
        with patch.dict(u.os.environ, LIMDEX_PINNED_BUILD="1"), patch.object(u.threading, "Thread") as thread:
            pinned = u.Updater(self.busy, self.window, 5100, enabled=True)
            pinned.open()
            self.assertEqual(pinned.check()["state"], "idle")
            thread.assert_not_called()

    def test_renamed_binary_cannot_update_a_neighbor(self):
        with patch.object(u.sys, "frozen", True, create=True), patch.object(u, "latest", return_value=self.release):
            self.app._discover()
            self.assertEqual(self.app.status()["state"], "manual")

    def test_no_unsigned_release(self):
        for body in ("", "<b>Release</b>", "Text\n\n<!-- limdex-update-v1 ../../source -->", stable()["body"]):
            with self.assertRaises(u.UpdateError):
                u.parse_release(dict(stable(), body=body))

    @patch.object(u, "_verify", return_value=True)
    def test_message_binds_application_version_commit_and_text(self, verify):
        self.assertEqual(u.parse_release(stable()), self.release)
        expected = f"limdex-update-v1\n{u.REPOSITORY}\nv2.10.3\n{self.release.commit}\n{self.release.notes}"
        verify.assert_called_once_with(expected.encode(), bytes(64))

    def test_signature_vector(self):
        if u.sys.platform == "win32":
            key, sig = bytes.fromhex("a33f941f0025fe56b0a732831864acfc50e7f40dc237678e2070979e1e644f3d8579a613747315245031b3f2dcff1ff45dc0f4ba11962198653578a4dd15256d"), bytes.fromhex("8764e65608f674e2a5cff9a0c6b894b718d306af04977583ccb028bd14b79710823e61c421c8d246ca0f532624b4951ecd25291fcc283f39991f89a0901edac6")
            self.assertTrue(u._verify(b"test release", sig, key))
            self.assertFalse(u._verify(b"edited release", sig, key))
            self.assertFalse(u._verify(b"test release", sig, u.PUBLIC_KEY))

    def test_discovery_does_not_install(self):
        with patch.object(u, "latest", return_value=self.release), patch.object(u, "prepare") as prepare:
            self.app._discover()
            self.assertEqual(self.app.status()["state"], "available")
            self.assertEqual(self.app.status()["notes"], self.release.notes)
            prepare.assert_not_called()
            self.app.restart()
            self.window.destroy.assert_not_called()

    def test_loopback_origin_and_offline_mode(self):
        with patch.object(u, "latest", return_value=self.release):
            self.app._discover()
        with patch.object(u.threading, "Thread") as worker:
            for url in ("http://localhost:5100/", "https://127.0.0.1:5100/", "http://127.0.0.1:5000/",
                        "http://127.0.0.1:5100@elsewhere.test/"):
                self.window.get_current_url.return_value = url
                self.app.start()
            self.app._enabled = False
            self.app.open()
            self.app.check()
            worker.assert_not_called()

    def test_only_one_build_and_only_on_request(self):
        with patch.object(u, "latest", return_value=self.release):
            self.app._discover()
        with patch.object(u.threading, "Thread") as worker:
            self.app.start()
            self.app.start()
            self.app.check()
            self.assertEqual(self.app.status()["state"], "building")
            worker.return_value.start.assert_called_once()

    def test_build_failure_keeps_app_running(self):
        with patch.object(u, "prepare", side_effect=Exception("sensitive path")):
            self.app._build()
        self.assertEqual(self.app.status()["state"], "error")
        self.assertNotIn("sensitive", self.app.status()["error"])
        self.window.destroy.assert_not_called()

    def test_ready_while_busy_and_failed_handoff_then_retry(self):
        stage = self.tempdir / "staged"
        with patch.object(u, "prepare", return_value=(stage, "a"*64)):
            self.app._build()
        with patch("core.update_swap.launch_swap", side_effect=[OSError(), None]) as swap:
            self.busy.return_value = True
            self.assertIn("Stop", self.app.restart()["error"])
            swap.assert_not_called()
            self.busy.return_value = False
            self.assertIn("installer", self.app.restart()["error"])
            self.window.destroy.assert_not_called()
            self.app.restart()
            self.app.restart()
            self.window.destroy.assert_called_once()

    def test_bad_tag_stops_before_checkout(self):
        with patch.object(u, "_tool", return_value="python.exe"), \
                patch.object(u, "_run", side_effect=[b"(3, 12)", b"", b"", b"b"*40]) as run:
            with self.assertRaisesRegex(u.UpdateError, "signed release"):
                u.build_release(self.release, self.tempdir, "x64")
            self.assertEqual(run.call_count, 4)

    def test_network_failure_safe(self):
        with patch.object(u, "latest", side_effect=OSError("private path")):
            self.app._discover()
        status = self.app.status()
        self.assertEqual(status["state"], "error")
        self.assertFalse(status["version"])
        self.assertNotIn("private", status["error"])

    def test_archive_integrity_target_and_traversal(self):
        root = self.tempdir
        target = root / "output"
        source = root / "input.zip"
        meta = dict(commit=self.release.commit, version=self.release.version, platform="Windows x64",
                    executable=u.EXECUTABLE, archive=source.name)
        for path in ("../other", "a:bad", "con", "A\\B", "/absolute", "_internal/entry"):
            with zipfile.ZipFile(source, "w") as package:
                package.writestr("SHA256SUMS.txt", "test")
                package.writestr("BUILD.json", json.dumps(meta))
                package.writestr(path, "synthetic")
            # Windows ZipInfo normalizes separators. Simulate an archive produced elsewhere.
            if path == "A\\B":
                source.write_bytes(source.read_bytes().replace(b"A/B", b"A\\B"))
            record = source.with_suffix(".zip.build.json")
            record.write_text(json.dumps(dict(meta, sha256=u._hash(source))))
            with self.assertRaises(u.UpdateError):
                u.stage_package(source, self.release, "x86", target)
            if path != "_internal/entry":
                with self.assertRaises(u.UpdateError):
                    u.stage_package(source, self.release, "x64", target)
                self.assertFalse(target.exists())
            else:
                self.assertEqual(u.stage_package(source, self.release, "x64", target), sha256(b"test").hexdigest())
                source.write_bytes(b"changed")
                with self.assertRaisesRegex(u.UpdateError, "checksum"):
                    u.stage_package(source, self.release, "x64", target)

    def test_failed_second_activity_check_cancels_handoff(self):
        worker = Mock()
        worker.poll.return_value = None
        self.busy.side_effect = [False, RuntimeError()]
        with patch.object(u, "prepare", return_value=(self.tempdir, "a"*64)):
            self.app._build()
        with patch("core.update_swap.launch_swap", return_value=worker):
            self.assertIn("installer", self.app.restart()["error"])
        worker.terminate.assert_called_once()
        worker.wait.assert_called_once()
        self.window.destroy.assert_not_called()

    def test_tool_lookup_only_uses_explicit_directories(self):
        tool = self.tempdir / "git.exe"
        tool.touch()
        self.assertIsNone(u._tool("git.exe", {"PATH": "."}))
        self.assertEqual(u._tool("git.exe", {"PATH": str(self.tempdir)}), str(tool))

    def test_cancel_skips_subsequent_steps(self):
        u._build_context.stop = self.app._stop
        try:
            self.app.close()
            with patch.object(u.subprocess, "Popen") as launch, self.assertRaises(u.UpdateError):
                u._run([], self.tempdir, {})
            launch.assert_not_called()
        finally:
            del u._build_context.stop

    @unittest.skipUnless(u.sys.platform == "win32", "Windows build process")
    def test_native_tool_completes_or_times_out(self):
        args = [u.sys.executable, "-I", "-c"]
        env = u._environment()
        self.assertEqual(u._run(args + ["print('done')"], self.tempdir, env), b"done")
        with self.assertRaisesRegex(u.UpdateError, "timed out"):
            u._run(args + ["import time; time.sleep(20)"], self.tempdir, env, timeout=0.1)
