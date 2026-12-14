"""Exercise the optional host installer with a fake registry and a temporary folder."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from extension import register_host as host


class HostRegistrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "Example & (test)"
        root.mkdir()
        (root / "run_host.bat").touch()
        self.enterContext(patch.object(host, "ROOT", root))
        self.manifest = root / f"{host.HOST}.json"
        self.registry = Mock()
        self.registry.QueryValue.side_effect = FileNotFoundError

    def test_rejects_invalid_ids_before_accessing_registry(self):
        for value in ("", "a" * 31, "A" * 32, "q" * 32, "a" * 32 + "& echo", "../test"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                host.change(self.registry, value)
        self.assertFalse(self.registry.mock_calls)
        self.assertFalse(self.manifest.exists())

    def test_installs_one_current_user_origin_and_removes_it(self):
        identity = "ab" * 16
        host.change(self.registry, identity)
        manifest = json.loads(self.manifest.read_text())
        self.assertEqual(manifest["allowed_origins"], [f"chrome-extension://{identity}/"])
        self.assertEqual(manifest["path"], str(host.ROOT / "run_host.bat"))
        key = rf"Software\Google\Chrome\NativeMessagingHosts\{host.HOST}"
        self.registry.SetValue.assert_called_once_with(
            self.registry.HKEY_CURRENT_USER, key, self.registry.REG_SZ, str(self.manifest))
        self.registry.QueryValue.side_effect = None
        self.registry.QueryValue.return_value = str(self.manifest)
        host.change(self.registry)
        self.registry.DeleteKey.assert_called_once_with(self.registry.HKEY_CURRENT_USER, key)
        self.assertFalse(self.manifest.exists())

    def test_other_installation_is_never_replaced_or_uninstalled(self):
        self.registry.QueryValue.side_effect = None
        self.registry.QueryValue.return_value = str(self.manifest.parent.parent / self.manifest.name)
        for value in (None, "a" * 32):
            with self.assertRaisesRegex(ValueError, "different folder"):
                host.change(self.registry, value)
        self.registry.DeleteKey.assert_not_called()
        self.registry.SetValue.assert_not_called()
