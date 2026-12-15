"""Archive integrity checks independent of a real build or Git repository."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

from tools.release_files import write_archive


class PayloadTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.package = Path(temp.name) / "test"
        self.package.mkdir()
        self.out = self.package.with_suffix(".zip")
        (self.package / "LICENSE").write_text("Fixture notice", encoding="utf-8")
        self.source = {"commit": "a" * 40}

    def test_all_files_and_archive_hashes_match(self):
        write_archive(self.package, {"LICENSE"}, self.out, self.source)
        with zipfile.ZipFile(self.out) as archive:
            self.assertEqual(set(archive.namelist()), {"LICENSE", "BUILD.json", "SHA256SUMS.txt"})
            self.assertEqual(json.loads(archive.read("BUILD.json"))["commit"], self.source["commit"])
            checksums = archive.read("SHA256SUMS.txt")
            self.assertNotIn(b"\r", checksums)
            self.assertTrue(checksums.endswith(b"\n"))
            lines = checksums.decode().splitlines()
            self.assertEqual(len(lines), 2)
            for line in lines:
                digest, name = line.split("  ", 1)
                self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), digest)
        digest = hashlib.sha256(self.out.read_bytes()).hexdigest()
        self.assertEqual(self.out.with_suffix(".zip.sha256").read_bytes(), f"{digest}  test.zip\n".encode())
        self.assertEqual(json.loads(self.out.with_suffix(".zip.build.json").read_text())["sha256"], digest)

    def test_rejects_extra_files_even_inside_known_directories(self):
        extra = self.package / "_internal/data"
        extra.mkdir(parents=True)
        (extra / "config.json").write_text("{}")
        with self.assertRaisesRegex(RuntimeError, "Unexpected"):
            write_archive(self.package, {"LICENSE"}, self.out, self.source)
        self.assertFalse(self.out.exists())
