"""Desktop authorization for an incoming Discord webhook. No client secret."""
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
import re
import secrets
import socket
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

import requests

from core import discord_connect, discord_vault

# Public Discord developer application ID, shared by both desktop apps.
APPLICATION_ID = "1582817862903660599"
ADDRESS = ("127.0.0.1", 51743)
CALLBACK = "/discord/callback"
REDIRECT_URI = f"http://{ADDRESS[0]}:{ADDRESS[1]}{CALLBACK}"
LIFETIME = 300


def client_id():
    value = os.environ.get("LIMDEX_DISCORD_CLIENT_ID", APPLICATION_ID).strip()
    return value if re.fullmatch(r"[1-9][0-9]{16,19}", value) else ""


def available():
    return bool(os.name == "nt" and client_id() and not discord_connect.offline())


def authorize_url(app_id, state, verifier):
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return "https://discord.com/oauth2/authorize?" + urlencode({
        "client_id": app_id, "redirect_uri": REDIRECT_URI, "response_type": "code",
        "scope": "webhook.incoming", "state": state, "prompt": "consent",
        "code_challenge_method": "S256", "code_challenge": challenge,
    })


def exchange(app_id, code, verifier):
    """Accept only the webhook issued to this app. Discard OAuth tokens."""
    response = requests.post("https://discord.com/api/v10/oauth2/token", data={
        "client_id": app_id, "code": code, "code_verifier": verifier,
        "grant_type": "authorization_code", "redirect_uri": REDIRECT_URI,
    }, timeout=(5, 12), allow_redirects=False)
    if response.status_code != 200:
        return False
    body = response.json()
    hook = body.get("webhook") if isinstance(body, dict) else None
    # The returned scope describes the OAuth access token, which we discard.
    # Discord can omit webhook.incoming there even when issuing a webhook.
    # Validate the incoming webhook from the PKCE exchange itself. add()
    # validates channel ID, webhook ID and token before protected storage.
    if (not isinstance(hook, dict) or hook.get("type") != 1
            or hook.get("application_id") != app_id):
        return False
    discord_vault.add(hook.get("channel_id"), hook.get("id"), hook.get("token"),
                      select_for_trades=True)
    return True


class _Loopback(HTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # Bind only to the numeric loopback address. Avoid reverse DNS.
        socket.socket.bind(self.socket, self.server_address)
        self.server_address = self.socket.getsockname()

    def handle_error(self, request, client_address):
        # Never print callback URLs, authorization codes or response bodies.
        pass


class _Callback(BaseHTTPRequestHandler):
    timeout = 2

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get_all("Host") != [f"{ADDRESS[0]}:{ADDRESS[1]}"] or len(self.path) > 4096:
            self.send_error(400)
            return
        try:
            parts = urlsplit(self.path)
            if parts.path != CALLBACK or parts.scheme or parts.netloc or parts.fragment:
                self.send_error(404)
                return
            fields = parse_qs(parts.query, keep_blank_values=True, max_num_fields=12)
        except ValueError:
            self.send_error(400)
            return
        result, message = self.server.flow.finish(fields)
        # Only fixed application copy is rendered here, never provider strings.
        body = ('<!doctype html><html lang="en"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<title>Limdex · Discord</title><style>body{color-scheme:light dark;'
                'background:Canvas;color:CanvasText;font:16px/1.5 system-ui;'
                'max-width:32rem;margin:12vh auto;padding:1rem}h1{font-size:1.5rem}</style>'
                '<h1>Limdex · Discord</h1><p>' + message + '</p>'
                '<p>You can close this tab and return to Limdex.</p></html>').encode()
        self.send_response(result)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Flow:
    """One short-lived browser handoff at a time, shared port across both apps."""
    def __init__(self):
        self.lock = threading.Lock()
        self.state = self.verifier = self.app_id = self.message = ""
        self.exchanging = False
        self.deadline = 0

    def _clear(self, message):
        self.state = self.verifier = self.app_id = ""
        self.exchanging = False
        self.message = message

    def status(self):
        with self.lock:
            if self.state and not self.exchanging and time.monotonic() >= self.deadline:
                self._clear("Discord authorization expired. Try again.")
            return bool(self.state), self.message

    def start(self):
        if not available():
            return 503, "Discord authorization is unavailable in this build."
        with self.lock:
            if self.state:
                return 409, "Finish or cancel the current connection first."
            try:
                server = _Loopback(ADDRESS, _Callback)
            except OSError:
                return 409, "Discord setup is already open or the callback port is busy."
            self.app_id = client_id()
            self.state = secrets.token_urlsafe(32)
            self.verifier = secrets.token_urlsafe(64)
            self.deadline = time.monotonic() + LIFETIME
            self.message = "Choose a channel in Discord."
            url = authorize_url(self.app_id, self.state, self.verifier)
        server.flow = self
        server.timeout = 0.25
        threading.Thread(target=self._listen, args=(server,), daemon=True).start()
        try:
            opened = webbrowser.open(url, new=2)
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            self.cancel()
            return 503, "Could not open the default browser."
        return 200, "Choose a channel in Discord."

    def _listen(self, server):
        with server:
            while self.status()[0]:
                server.handle_request()

    def cancel(self):
        with self.lock:
            if self.exchanging:
                return 409, "Discord is finishing the connection."
            if not self.state:
                return 409, "No connection is pending."
            self._clear("Connection canceled.")
            return 200, self.message

    def finish(self, fields):
        with self.lock:
            states = fields.get("state", [])
            if (not self.state or self.exchanging or time.monotonic() >= self.deadline
                    or len(states) != 1 or not states[0].isascii()
                    or not secrets.compare_digest(states[0], self.state)):
                return 400, "Invalid or expired connection request."
            if "error" in fields:
                self._clear("Connection declined. Existing channels are unchanged.")
                return 400, self.message
            codes = fields.get("code", [])
            if len(codes) != 1 or not re.fullmatch(r"[A-Za-z0-9._~-]{1,1024}", codes[0]):
                self._clear("Invalid Discord response. Try again.")
                return 400, self.message
            self.exchanging = True
        try:
            ok = available() and exchange(self.app_id, codes[0], self.verifier)
        except (requests.RequestException, ValueError, OSError, discord_vault.VaultError):
            ok = False
        with self.lock:
            self._clear("Discord connected." if ok else "Could not connect Discord. Try again.")
            return (200 if ok else 502), self.message
