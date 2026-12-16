"""Use only synthetic connections and temporary, per-test local app data."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from core import discord_vault as vault


EMPTY = {"configured": False, "destinations": [], "default": "", "routes": {}}
FAKE = "fixture-only-secret"


class PlatformTests(unittest.TestCase):
    def test_unsupported_platform_keeps_legacy_read_only_and_never_saves_plaintext(self):
        with patch.object(vault.os, "name", "posix"), patch.object(vault, "_path") as path:
            self.assertEqual(vault.snapshot(), EMPTY)
            self.assertIsNone(vault.lookup("11"))
            with self.assertRaises(vault.VaultError):
                vault.add("11", "22", FAKE)
            path.assert_not_called()


@unittest.skipUnless(os.name == "nt", "Windows DPAPI")
class VaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=self.tmp))
        self.path = Path(self.tmp) / "Limdex" / "Discord" / "connections.dpapi"

    def test_initial_reads_create_nothing_then_only_ciphertext_is_written(self):
        self.assertEqual(vault.snapshot(), EMPTY)
        self.assertIsNone(vault.lookup("11"))
        self.assertFalse(self.path.parent.exists())
        vault.add("11", "22", FAKE)
        self.assertEqual(vault.lookup("11"), ("22", FAKE))
        self.assertEqual(vault.snapshot(), {
            "configured": True, "default": "11", "routes": {},
            "destinations": [{"id": "11", "label": "Channel 11"}],
        })
        for file in self.path.parent.iterdir():
            self.assertNotIn(FAKE.encode(), file.read_bytes())

    def test_resetting_a_route_before_first_connection_never_creates_a_vault(self):
        with self.assertRaises(ValueError):
            vault.set_route("poster", "")
        self.assertFalse(self.path.exists())
        self.assertEqual(vault.snapshot(), EMPTY)
        vault.add("11", "22", FAKE)
        self.assertEqual(vault.notification_target("poster"), ("11", "22"))

    def test_reconnect_updates_one_channel_and_preserves_its_local_name(self):
        vault.add("11", "22", FAKE)
        vault.set_label("11", "  Alerts  ")
        vault.add("11", "33", FAKE + "-new")
        self.assertEqual(vault.lookup("11"), ("33", FAKE + "-new"))
        self.assertEqual(vault.snapshot()["destinations"], [{"id": "11", "label": "Alerts"}])
        vault.set_label("11", "")
        self.assertEqual(vault.snapshot()["destinations"][0]["label"], "Channel 11")

    def test_authorizing_in_trades_selects_one_destination_without_moving_market(self):
        vault.add("11", "22", FAKE, select_for_trades=True)
        self.assertEqual(vault.snapshot()["routes"], {})
        vault.add("33", "44", FAKE + "-deals")
        vault.set_route("adurite", "33")
        vault.add("55", "66", FAKE + "-trades", select_for_trades=True)
        self.assertEqual(vault.snapshot()["default"], "11")
        self.assertEqual(vault.snapshot()["routes"], {"adurite": "33", "trades": "55"})
        self.assertEqual(vault.notification_target("trades"), ("55", "66"))
        self.assertEqual(vault.notification_target("trade_alerts"), ("11", "22"))
        vault.remove("55")
        self.assertEqual(vault.notification_target("trades"), ("", ""))
        vault.add("77", "88", FAKE + "-reconnect", select_for_trades=True)
        self.assertEqual(vault.notification_target("trades"), ("77", "88"))
        self.assertEqual(vault.notification_target("adurite"), ("33", "44"))

    def test_delivery_rechecks_current_route_and_handles_disconnection(self):
        self.assertIsNone(vault.notification_target("poster"))
        vault.add("11", "22", FAKE)
        vault.add("33", "44", FAKE + "-two")
        self.assertEqual(vault.notification_target("poster"), ("11", "22"))
        self.assertEqual(vault.lookup("11", "poster"), ("22", FAKE))
        vault.set_route("poster", "33")
        self.assertIsNone(vault.lookup("11", "poster"))
        self.assertEqual(vault.notification_target("poster"), ("33", "44"))
        self.assertEqual(vault.notification_target("trade_alerts"), ("11", "22"))
        vault.remove("33")
        self.assertEqual(vault.notification_target("poster"), ("", ""))
        self.assertIsNone(vault.lookup("11", "poster"))
        self.assertIsNone(vault.lookup("33", "poster"))
        vault.remove("11")
        self.assertEqual(vault.notification_target("trade_alerts"), ("", ""))
        with self.assertRaises(ValueError):
            vault.notification_target("sender")

    def test_removal_never_reassigns_private_routes_or_revives_old_credentials(self):
        vault.add("11", "22", FAKE)
        vault.add("33", "44", FAKE + "-two")
        self.assertEqual(vault.snapshot()["default"], "11")
        vault.set_route("trades", "33")
        vault.set_route("poster", "11")
        vault.remove("33")
        self.assertIsNone(vault.lookup("33"))
        self.assertEqual(vault.snapshot()["routes"], {"trades": "", "poster": "11"})
        vault.set_route("trades", "")
        self.assertNotIn("trades", vault.snapshot()["routes"])
        vault.add("55", "66", FAKE + "-three")
        vault.remove("11")
        self.assertEqual(vault.snapshot()["default"], "")
        self.assertEqual(vault.snapshot()["routes"], {"poster": ""})
        vault.set_route("default", "55")
        self.assertEqual(vault.snapshot()["default"], "55")
        vault.remove("55")
        self.assertTrue(vault.snapshot()["configured"])
        self.assertEqual(vault.snapshot()["destinations"], [])

    def test_invalid_entries_and_unknown_destinations_never_mutate_the_file(self):
        vault.add("11", "22", FAKE)
        before = self.path.read_bytes()
        for fn, args in (
                (vault.set_route, ("poster", "99")),
                (vault.set_route, ("sender", "11")),
                (vault.set_route, ("default", "")),
                (vault.set_label, ("11", "x" * 49)),
                (vault.set_label, ("11", "Alerts\nB")),
                (vault.set_label, ("11", "https://example.invalid/")),
                (vault.remove, ("99",)),
                (vault.add, ("bad", "22", FAKE)),
                (vault.add, ("11", "2/3", FAKE)),
                (vault.add, ("11", "22", FAKE + "/extra"))):
            with self.subTest(action=fn.__name__), self.assertRaises(ValueError) as caught:
                fn(*args)
            self.assertNotIn(FAKE, str(caught.exception))
            self.assertEqual(self.path.read_bytes(), before)

    def test_corrupt_or_unrecognized_data_fails_closed(self):
        vault.add("11", "22", FAKE)
        invalid = json.dumps({"version": 2, "token": FAKE}).encode()
        for value in (b"", b"corrupt", vault._dpapi(invalid)):
            self.path.write_bytes(value)
            for fn, args in ((vault.snapshot, ()), (vault.lookup, ("11",)),
                             (vault.add, ("33", "44", FAKE))):
                with self.assertRaises(vault.VaultError) as caught:
                    fn(*args)
                self.assertNotIn(FAKE, str(caught.exception))
            self.assertEqual(self.path.read_bytes(), value)

    def test_write_failure_preserves_existing_file_and_releases_lock(self):
        vault.add("11", "22", FAKE)
        before = self.path.read_bytes()
        with patch.object(os, "replace", side_effect=PermissionError(FAKE)):
            with self.assertRaises(vault.VaultError) as caught:
                vault.add("11", "33", FAKE + "-new")
        self.assertNotIn(FAKE, str(caught.exception))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(len(list(self.path.parent.iterdir())), 2)
        self.assertEqual(vault.lookup("11"), ("22", FAKE))

    def test_second_process_observes_first_process_edit(self):
        vault.add("11", "22", FAKE)
        # Simulate Market and Trades editing distinct fields concurrently.
        script = """
from core import discord_vault as vault
with vault._store(edit=True) as data:
    data['channels']['11']['label'] = 'Alerts'
    print('locked', flush=True)
    import time
    time.sleep(0.3)
"""
        with subprocess.Popen([sys.executable, "-B", "-c", script], text=True,
                              cwd=Path(__file__).resolve().parents[1],
                              env=dict(os.environ, LOCALAPPDATA=self.tmp),
                              stdout=subprocess.PIPE) as writer:
            self.assertEqual(writer.stdout.readline().strip(), "locked")
            vault.set_route("adurite", "11")
            self.assertEqual(writer.wait(timeout=5), 0)
        snapshot = vault.snapshot()
        self.assertEqual(snapshot["destinations"][0]["label"], "Alerts")
        self.assertEqual(snapshot["routes"], {"adurite": "11"})
