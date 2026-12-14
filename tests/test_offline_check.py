"""Offline launch policy must block providers before lookup."""
import unittest
from unittest.mock import patch
from core import offline_check


class OfflineChecks(unittest.TestCase):
    def test_rejects_provider_lookups_and_connections(self):
        events, denied = [], []
        with patch.object(offline_check.sys, "addaudithook", events.append), \
             patch.dict(offline_check.os.environ):
            offline_check.guard(denied.append)
        audit, = events
        for event, args in (
            ("socket.getaddrinfo", ("example.invalid", 443, 0, 0, 0)),
            ("socket.connect", (None, ("192.0.2.1", 443))),
            ("socket.sendto", (None, ("2001:db8::2", 443))),
        ):
            with self.assertRaises(OSError):
                audit(event, args)
        for host in ("127.0.0.1", "::1", "localhost"):
            audit("socket.connect", (None, (host, 5000)))
        self.assertEqual(len(denied), 3)

    def test_blank_first_launch_skips_session_initialization(self):
        from core.roblox_api import RobloxClient
        with patch.object(RobloxClient, "get_csrf_token") as lookup:
            self.assertIsNone(RobloxClient("").x_csrf_token)
        lookup.assert_not_called()
