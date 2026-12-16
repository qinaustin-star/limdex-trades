"""Exercise desktop consent on loopback, with no Discord login or external traffic."""
import base64
import hashlib
import http.client
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

from flask import Flask
import requests

from core import discord_connect as routes, discord_oauth as oauth, discord_vault as vault
from webui import discord_connections as api

PUBLIC_ID = "123456789012345678"
FAKE_TOKEN = "synthetic-hook-only"
PREFIX = "/api/discord/connect/"


def reply(**kwargs):
    hook = dict(application_id=PUBLIC_ID, type=1, id="23", channel_id="47", token=FAKE_TOKEN)
    hook.update(kwargs)
    return Mock(status_code=200, json=lambda: {
        "webhook": hook, "scope": "webhook.incoming", "access_token": "synthetic-oauth-only",
    })


class ConsentTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(oauth, "available", return_value=True))
        self.enterContext(patch.object(oauth, "client_id", return_value=PUBLIC_ID))
        self.save = self.enterContext(patch.object(vault, "add"))
        self.post = self.enterContext(patch.object(requests, "post", return_value=reply()))
        self.browser = self.enterContext(patch.object(oauth.webbrowser, "open", return_value=True))
        self.flow = oauth.Flow()

    def pending(self):
        self.flow.app_id, self.flow.state, self.flow.verifier = PUBLIC_ID, "state", "verifier"
        self.flow.deadline = time.monotonic() + 30
        return {"code": ["test-code"], "state": ["state"]}

    def test_loopback_consent_uses_pkce_and_rejects_spoofed_callback(self):
        server = oauth._Loopback(("127.0.0.1", 0), oauth._Callback)
        host, port = server.server_address
        redirect = f"http://{host}:{port}{oauth.CALLBACK}"
        self.enterContext(patch.object(oauth, "ADDRESS", (host, port)))
        self.enterContext(patch.object(oauth, "REDIRECT_URI", redirect))
        self.enterContext(patch.object(oauth, "_Loopback", return_value=server))
        stopped = threading.Event()
        listen = self.flow._listen

        def listener(s):
            try:
                listen(s)
            finally:
                stopped.set()

        self.flow._listen = listener
        self.addCleanup(self.flow.cancel)
        self.assertEqual(self.flow.start()[0], 200)
        self.assertEqual(self.flow.start()[0], 409)
        self.assertTrue(self.flow.status()[0])
        url = urlsplit(self.browser.call_args.args[0])
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "discord.com", "/oauth2/authorize"))
        q = parse_qs(url.query)
        self.assertEqual(q["scope"], ["webhook.incoming"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(q["redirect_uri"], [redirect])
        self.assertNotIn("code_verifier", q)

        def callback(state, host_header=None):
            conn = http.client.HTTPConnection(host, port, timeout=4)
            try:
                query = urlencode({"state": state, "code": "example-code"})
                headers = {"Host": host_header} if host_header else {}
                conn.request("GET", oauth.CALLBACK + "?" + query, headers=headers)
                response = conn.getresponse()
                body = response.read()
                for value in (FAKE_TOKEN, "synthetic-oauth-only", "example-code", state):
                    self.assertNotIn(value.encode(), body)
                return response.status, response.getheader("Cache-Control")
            finally:
                conn.close()

        state = q["state"][0]
        self.assertEqual(callback(state, "other.invalid")[0], 400)
        self.assertEqual(callback("wrong-state")[0], 400)
        self.post.assert_not_called()
        self.assertEqual(callback(state), (200, "no-store"))
        self.assertTrue(stopped.wait(4))
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(self.post.call_args.args, ("https://discord.com/api/v10/oauth2/token",))
        args = self.post.call_args.kwargs
        self.assertFalse(args["allow_redirects"])
        self.assertNotIn("client_secret", args["data"])
        self.assertEqual(args["data"]["redirect_uri"], redirect)
        verifier = args["data"]["code_verifier"]
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        self.assertEqual(q["code_challenge"][0], base64.urlsafe_b64encode(digest).rstrip(b"=").decode())
        self.save.assert_called_once_with("47", "23", FAKE_TOKEN, select_for_trades=True)
        self.assertEqual(self.flow.finish({"state": [state], "code": ["again"]})[0], 400)
        self.assertFalse(self.flow.status()[0])
        self.assertFalse(self.flow.verifier)

    def test_cancel_timeout_denial_duplicate_or_bad_code_never_exchange(self):
        fields = self.pending()
        self.flow.cancel()
        self.assertEqual(self.flow.finish(fields)[0], 400)
        fields = self.pending()
        self.flow.deadline = 0
        self.assertFalse(self.flow.status()[0])
        self.assertEqual(self.flow.finish(fields)[0], 400)
        for delta in ({"error": ["declined"]}, {"code": ["one", "two"]},
                      {"state": ["state", "state"]}, {"code": [""]}, {"state": ["ø"]}):
            self.assertEqual(self.flow.finish({**self.pending(), **delta})[0], 400)
        self.post.assert_not_called()
        self.save.assert_not_called()

    def test_invalid_provider_or_network_failure_discloses_nothing(self):
        for response in (reply(application_id="other"), reply(type=2), Mock(status_code=302),
                         Mock(status_code=200, json=lambda: []),
                         requests.ConnectionError("sensitive-transport-text")):
            self.post.side_effect = [response]
            code, msg = self.flow.finish(self.pending())
            self.assertEqual(code, 502)
            self.assertNotIn("sensitive", msg)
            self.assertFalse(self.flow.status()[0])
        self.save.assert_not_called()

    def test_issued_hook_is_the_grant_even_if_access_token_scope_is_empty(self):
        body = reply().json()
        body["scope"] = ""
        self.post.return_value = Mock(status_code=200, json=lambda: body)
        self.assertEqual(self.flow.finish(self.pending())[0], 200)
        self.save.assert_called_once_with("47", "23", FAKE_TOKEN, select_for_trades=True)
        self.save.reset_mock()
        body["webhook"]["application_id"] = "unrelated"
        self.assertEqual(self.flow.finish(self.pending())[0], 502)
        self.save.assert_not_called()

    def test_busy_port_never_opens_browser(self):
        with patch.object(oauth, "_Loopback", side_effect=OSError):
            self.assertEqual(self.flow.start()[0], 409)
        self.browser.assert_not_called()

    def test_missing_public_id_does_not_generate_a_fake_one(self):
        with patch.dict(os.environ, LIMDEX_DISCORD_CLIENT_ID="invalid"):
            with patch.object(oauth, "available", return_value=False):
                self.assertEqual(self.flow.start()[0], 503)
        self.browser.assert_not_called()


class SettingsTests(unittest.TestCase):
    def setUp(self):
        test_dir = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=test_dir))
        self.enterContext(patch.object(routes, "offline", return_value=False))
        self.open = self.enterContext(patch.object(oauth.webbrowser, "open"))
        self.post = self.enterContext(patch.object(requests, "post"))
        app = Flask(__name__)
        api.register(app)
        self.client = app.test_client()

    def test_unconfigured_no_post_no_web_permissions(self):
        with patch.dict(os.environ, LIMDEX_DISCORD_CLIENT_ID=""):
            state = self.client.get(PREFIX + "status")
            self.assertFalse(state.json["available"])
            self.assertFalse(state.json["connected"])
            self.assertEqual(state.headers["Cache-Control"], "no-store")
            self.assertEqual(self.client.post(PREFIX + "start", json={}).status_code, 503)
        self.open.assert_not_called()
        self.post.assert_not_called()

    def test_reject_invalid_origins_content_and_unknown_destinations(self):
        for headers in ({"Origin": "http://localhost:5678"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Sec-Fetch-Site": "same-site"}, {"Origin": "null"}):
            self.assertEqual(self.client.post(PREFIX + "start", headers=headers, json={}).status_code, 403)
        for options in ({"data": "{}"}, {"json": ["not-an-object"]}, {"json": {"url": "invalid"}},
                        {"json": {"id": 1}}, {"json": {"id": "invalid"}}, {"json": {"id": "1" * 2100}}):
            self.assertEqual(self.client.post(PREFIX + "test", **options).status_code, 400)
        self.assertEqual(self.client.post(PREFIX + "test", json={"id": "999"}).status_code, 404)
        self.post.assert_not_called()
        self.open.assert_not_called()

    def test_offline_never_reads_store_or_connects(self):
        with patch.object(routes, "offline", return_value=True), patch.object(vault, "snapshot") as snap:
            self.assertFalse(self.client.get(PREFIX + "status").json["available"])
            self.assertEqual(self.client.post(PREFIX + "start", json={}).status_code, 503)
            snap.assert_not_called()
        self.open.assert_not_called()
        self.post.assert_not_called()

    def test_locked_storage_preserves_privacy(self):
        with patch.object(vault, "notification_target", side_effect=vault.VaultError):
            self.assertEqual(routes.resolve("trades", "legacy", "3"), ("", ""))
        with patch.object(vault, "snapshot", side_effect=vault.VaultError(FAKE_TOKEN)):
            response = self.client.get(PREFIX + "status")
            self.assertEqual(response.status_code, 503)
            self.assertNotIn(FAKE_TOKEN, response.get_data(as_text=True))

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_shared_route_test_delivery_and_safe_removal(self):
        def change(action, **data):
            response = self.client.post(PREFIX + action, json=data)
            self.assertEqual(response.status_code, 200, response.data)
            self.assertNotIn(FAKE_TOKEN, response.get_data(as_text=True))
        self.assertEqual(routes.resolve("trades", "old", "5"), ("old", "5"))
        vault.add("47", "23", FAKE_TOKEN)
        for feature in routes.FEATURES:
            self.assertEqual(routes.resolve(feature, "old", "5")[1], "47")
        original = routes.resolve("trades", "", "")
        vault.add("51", "31", "another-test-hook")
        change("label", id="51", label="Deals")
        for feature in ("default", "poster", "trade_alerts", "adurite"):
            denied = self.client.post(PREFIX + "route", json={"feature": feature, "id": "51"})
            self.assertEqual(denied.status_code, 400)
        self.assertEqual(vault.snapshot()["default"], "47")
        self.assertEqual(vault.snapshot()["routes"], {})
        change("route", feature="trades", id="51")
        self.assertIsNone(routes.webhook_target(*original))
        self.assertEqual(routes.resolve("poster", "", "")[1], "47")
        selected = routes.resolve("trades", "", "")
        self.assertEqual(routes.webhook_target(*selected), ("31", "another-test-hook"))
        state = self.client.get(PREFIX + "status")
        self.assertTrue(state.json["connected"])
        self.assertEqual(state.json["routes"]["trades"], "51")
        self.assertNotIn(FAKE_TOKEN, state.get_data(as_text=True))
        self.post.assert_not_called()
        self.post.return_value = Mock(status_code=200, headers={}, json=lambda: {"id": "761"})
        change("test", id="47")
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(self.post.call_args.kwargs["json"]["allowed_mentions"]["parse"], [])
        vault.add("51", "37", "replacement-test-hook")
        self.assertIsNone(routes.webhook_target(*selected))
        change("disconnect", id="51")
        self.assertEqual(routes.resolve("trades", "old", "5"), ("", ""))
        change("route", feature="trades", id="")
        self.assertEqual(routes.resolve("trades", "", "")[1], "47")
        change("disconnect", id="47")
        self.assertEqual(routes.resolve("poster", "old", "5"), ("", ""))
