"""Run credential-sync consent and transport boundaries with fake browser APIs."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

class ExtensionSetupManifest(unittest.TestCase):
    def test_site_access_is_optional_and_setup_files_are_packaged(self):
        manifest = json.loads((ROOT / "extension/manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn("host_permissions", manifest)
        self.assertEqual(set(manifest["permissions"]), {"cookies", "storage", "nativeMessaging", "alarms"})
        self.assertEqual(len(manifest["optional_host_permissions"]), 4)
        self.assertEqual(manifest["action"]["default_popup"], "popup.html")
        self.assertEqual(manifest["icons"], manifest["action"]["default_icon"])
        self.assertEqual(set(manifest["icons"]), {"16", "32", "48", "128"})
        for name in ("presence.js", "popup.html", "popup.css", "palette.css", "popup.js", "sync_settings.js",
                     *manifest["icons"].values()):
            self.assertTrue((ROOT / "extension" / name).is_file(), name)

@unittest.skipUnless(NODE, "Node required")
class ExtensionSyncContracts(unittest.TestCase):
    def test_opt_in_service_isolation_and_safe_status(self):
        result = subprocess.run([NODE, "--test", str(ROOT / "tests/credential_sync_checks.cjs")],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

if __name__ == "__main__":
    unittest.main()
