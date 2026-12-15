"""Exercise the release gates with disposable files and no network."""
import base64
from email.message import Message
import hashlib
from importlib.metadata import PackagePath
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from tools import redistribution as terms
from tools import release_env
from tools.release_files import write_archive


class RedistributionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.package = self.root / "dist"
        self.package.mkdir()

    def write(self, name, data=b"fixture"):
        path = self.package / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
        return path

    def install(self, files):
        entries = []
        for name, data in files.items():
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
            entry = PackagePath(name)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            entry.hash = SimpleNamespace(mode="sha256", value=digest)
            entries.append(entry)
        dist = SimpleNamespace(files=entries, locate_file=self.root.joinpath, version="1", metadata=Message())
        mock = patch.object(terms.metadata, "distribution", return_value=dist)
        mock.start()
        self.addCleanup(mock.stop)

    def test_zip_excludes_runtime_after_checking_the_whole_folder(self):
        dll = "_internal/VCRUNTIME140.dll"
        members = {"app.exe", dll}
        for name in members:
            self.write(name)
        output = self.root / "release.zip"

        def package():
            write_archive(self.package, members, output, {"commit": "example"},
                          local_only=terms.local_runtimes(members))

        extra = self.write("stray.bin")
        with self.assertRaisesRegex(RuntimeError, "Unexpected package files"):
            package()
        self.assertFalse(output.exists())
        extra.unlink()
        package()
        with ZipFile(output) as archive:
            self.assertEqual(set(archive.namelist()), {"app.exe", "BUILD.json", "SHA256SUMS.txt"})
            self.assertNotIn(dll.encode(), archive.read("SHA256SUMS.txt"))
        self.assertTrue((self.package / dll).exists())

    def test_unverified_interpreter_is_never_extracted(self):
        destination = self.root / "runtime"
        for arch in ("x86", "x64"):
            with self.subTest(arch=arch), self.assertRaisesRegex(ValueError, "checksum mismatch"):
                release_env.unpack(io.BytesIO(b"altered runtime"), destination, arch)
            self.assertFalse(destination.exists())

    def test_executable_must_match_the_selected_target(self):
        header = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0"
        for arch, machine, other in (("x86", 0x014C, "x64"), ("x64", 0x8664, "x86")):
            image = self.write("app.exe", header + machine.to_bytes(2, "little"))
            release_env.require_machine(image, arch)
            with self.assertRaisesRegex(RuntimeError, "Expected Windows"):
                release_env.require_machine(image, other)
        for malformed in (b"MZ", header[:-4], header + b"\x64\xaa"):
            with self.assertRaises(RuntimeError):
                release_env.require_machine(self.write("app.exe", malformed), "x86")

    def test_reviewed_targets_include_matching_interop_and_all_runtime_loaders(self):
        self.assertEqual(set(release_env.ARCHIVES), {"x86", "x64"})
        self.assertEqual(set(terms.MANIFESTS), {"x86", "x64"})
        self.assertNotEqual(release_env.ARCHIVES["x86"][1], release_env.ARCHIVES["x64"][1])
        for arch, filename in terms.MANIFESTS.items():
            with self.subTest(arch=arch):
                manifest = json.loads((terms.TERMS / filename).read_bytes())
                files = manifest["binaries"]
                self.assertEqual({p for p in files if "WebBrowserInterop" in p},
                                 {f"_internal/webview/lib/WebBrowserInterop.{arch}.dll"})
                for folder in ("win-x86", "win-x64", "win-arm64"):
                    self.assertIn(f"_internal/webview/lib/runtimes/{folder}/native/WebView2Loader.dll", files)
                suffix = "win32" if arch == "x86" else "win_amd64"
                self.assertIn(f"_internal/_cffi_backend.cp312-{suffix}.pyd", files)
                for name, digest in manifest["notices"].items():
                    self.assertEqual(hashlib.sha256((terms.TERMS / name).read_bytes()).hexdigest(), digest)

    def test_release_rejects_unreviewed_interpreter_and_license(self):
        with patch.object(release_env.sys, "version_info", (3, 12, 10)):
            with self.assertRaisesRegex(RuntimeError, "release environment"):
                release_env.runtime_metadata()
        with (patch.object(release_env.sys, "version_info", (3, 12, 16)),
              patch.object(release_env.sys, "base_prefix", str(self.root)),
              patch.object(release_env.ssl, "OPENSSL_VERSION", "OpenSSL 3.5.10 1 Dec 2026")):
            (self.root / "LICENSE.txt").write_bytes(b"changed")
            with self.assertRaisesRegex(RuntimeError, "license"):
                release_env.runtime_metadata()

    def test_unexpected_runtime_requires_review(self):
        for name in ("_internal/MSVCP140.dll", "_internal/other/vcruntime140.dll", "ucrtbase.dll"):
            with self.subTest(name=name), self.assertRaisesRegex(RuntimeError, "Unexpected Windows runtime"):
                terms.local_runtimes({name})

    def test_native_and_notice_hashes_and_membership(self):
        name = "_internal/webview/lib/test.dll"
        digest = hashlib.sha256(b"fixture").hexdigest()
        binary = self.write(name)
        docs = {"MPL-2.0.txt": digest, "WebView2-LICENSE.txt": digest, "WebView2-NOTICE.txt": digest}
        docs["pywebview-JavaScript-MIT.txt"] = digest
        docs["Windows-Python-NOTICES.txt"] = digest
        for doc in docs:
            (self.root / doc).write_bytes(b"fixture")
        manifest = self.root / "reviewed.json"
        manifest.write_text(json.dumps({"binaries": {name: digest}, "notices": docs, "javascript": {}}))

        def check(members):
            return terms.reviewed_notices(self.package, members, self.root)

        self.assertEqual(len(check({name})), 5)
        with self.assertRaisesRegex(RuntimeError, "changed components"):
            check({name, "_internal/libssl-3.dll"})
        runtime_notice = self.root / "Windows-Python-NOTICES.txt"
        runtime_notice.write_bytes(b"altered")
        with self.assertRaisesRegex(RuntimeError, "Changed third-party notice"):
            check({name})
        runtime_notice.write_bytes(b"fixture")
        for members in (set(), {name, "_internal/curl_cffi/_wrapper.pyd"}, {name, "_internal/PIL/extra.dll"}):
            with self.assertRaisesRegex(RuntimeError, "changed components"):
                check(members)
        (self.root / "MPL-2.0.txt").write_bytes(b"edited")
        with self.assertRaisesRegex(RuntimeError, "Changed third-party notice"):
            check({name})
        binary.write_bytes(b"edited")
        with self.assertRaisesRegex(RuntimeError, "Unreviewed component"):
            check({name})

    def test_source_must_be_complete_external_and_unmodified(self):
        files = {"certifi/__init__.py": b"init", "certifi/core.py": b"code",
                 "certifi/py.typed": b"", "certifi/cacert.pem": b"certificates"}
        self.install(files)
        members = {"_internal/" + p for p in files}
        for p, data in files.items():
            self.write("_internal/" + p, data)
        terms.verify_sources(self.package, members, {}, ["certifi"])
        with self.assertRaisesRegex(RuntimeError, "Missing separate library"):
            terms.verify_sources(self.package, members - {"_internal/certifi/cacert.pem"}, {}, ["certifi"])
        with self.assertRaisesRegex(RuntimeError, "Frozen copy"):
            terms.verify_sources(self.package, members, {"certifi.core"}, ["certifi"])
        self.write("_internal/certifi/core.py", b"edited")
        with self.assertRaisesRegex(RuntimeError, "unmodified"):
            terms.verify_sources(self.package, members, {}, ["certifi"])

    def test_missing_and_tampered_license_text_fails(self):
        lock = self.root / "requirements.lock.txt"
        lock.write_text("pystray==1\n")
        self.install({"COPYING": b"GPL"})
        with self.assertRaisesRegex(RuntimeError, "Missing required license"):
            terms.dependency_notices(lock)
        (self.root / "COPYING").write_bytes(b"edited")
        with self.assertRaisesRegex(RuntimeError, "RECORD"):
            terms.dependency_notices(lock)
        lock.write_text("pystray==2\n")
        with self.assertRaisesRegex(RuntimeError, "version"):
            terms.dependency_notices(lock)
