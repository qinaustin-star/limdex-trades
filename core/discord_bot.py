"""Discord channel notifications via an authorized webhook or a legacy bot."""
import json
import hashlib
import re
import threading
import weakref

import requests
from core import discord_connect, rate_limits as rate
from core.discord_vault import VaultError

API = "https://discord.com/api/v10"
_buckets = {}
_denied = weakref.WeakKeyDictionary()
_lock = threading.RLock()


class DeliveryUnknown(RuntimeError):
    """No delivery acknowledgement; callers must not create a replacement."""
    outcome = "unknown"


class Rejected(requests.HTTPError):
    def __init__(self, status):
        self.status = status
        super().__init__(f"Discord notification rejected: HTTP {status}")


def _scopes(key, channel, method):
    bucket = _buckets.get((key, channel, method), ("route", method))
    # Incoming webhooks have no Authorization header. Discord applies
    # their global limit to the IP, across all webhook destinations.
    identity = "incoming-webhooks" if key.startswith("hook:") else key
    return [("discord_global", identity), ("discord_resource", channel),
            ("discord_bucket", key, channel, bucket)]


def _request(method, token, channel, payload, files=None, timeout=15, message_id=None):
    """One request at most. Never sleep or automatically replay a mutation."""
    channel = str(channel)
    hook = str(token).startswith(discord_connect.PREFIX)
    if hook:
        # The service retains only a route reference. Recheck it at the
        # send boundary, including after a cooldown or disconnection.
        target = discord_connect.webhook_target(token, channel)
        if not target:
            return False, 403, None, None
        hook_id, secret = target
        if (not re.fullmatch(r"[1-9][0-9]{0,19}", str(hook_id))
                or not isinstance(secret, str)
                or not re.fullmatch(r"[A-Za-z0-9_.-]{3,256}", secret)):
            return False, 403, None, None
        key = f"hook:{hook_id}"
    else:
        # A bot notification may have been queued before the user switched
        # to connected channels. Never post to that obsolete destination.
        try:
            if discord_connect.snapshot()["configured"]:
                return False, 403, None, None
        except (VaultError, OSError, ValueError):
            return False, 403, None, None
        key = hashlib.sha256(str(token).encode()).hexdigest()
    context = (key, channel)
    worker = threading.current_thread()
    with _lock:
        denied = _denied.get(worker, {}).get(context)
        if denied:
            return False, denied, None, None
        left = max(rate.remaining(scope) for scope in _scopes(key, channel, method))
    if left > 0:
        return False, 429, left, None
    if hook:
        url = f"{API}/webhooks/{hook_id}/{secret}"
        params = {"with_components": "true"}
        if method == "POST":
            params["wait"] = "true"
        else:
            if not re.fullmatch(r"[0-9]{1,20}", str(message_id)):
                return False, 400, None, None
            url += f"/messages/{message_id}"
        kwargs = {"params": params, "timeout": timeout, "allow_redirects": False}
        payload = {"allowed_mentions": {"parse": []}, **payload}
    else:
        url = f"{API}/channels/{channel}/messages"
        if message_id is not None:
            url += f"/{message_id}"
        kwargs = {"headers": {"Authorization": f"Bot {token}"}, "timeout": timeout}
    if files:
        for attachment in files.values():
            if len(attachment) > 1 and hasattr(attachment[1], "seek"):
                attachment[1].seek(0)
        kwargs.update(data={"payload_json": json.dumps(payload)}, files=files)
    else:
        kwargs["json"] = payload
    try:
        request = requests.post if method == "POST" else requests.patch
        r = request(url, **kwargs)
    except (requests.RequestException, ValueError):
        # Request exceptions can include a webhook URL with its secret.
        raise DeliveryUnknown("Discord notification delivery unknown; check the channel before retrying") from None
    h = rate.headers_of(getattr(r, "headers", {}))
    try:
        body = r.json()
    except (ValueError, TypeError):
        body = None
    with _lock:
        bucket = h.get("x-ratelimit-bucket")
        if bucket:
            _buckets[(key, channel, method)] = bucket
        scopes = _scopes(key, channel, method)
        delay, basis = rate.rate_delay("discord", r.status_code, h, body)
        if delay is not None:
            if (isinstance(body, dict) and body.get("global") is True
                    or h.get("x-ratelimit-global", "").lower() == "true"):
                scope = scopes[0]
            elif h.get("x-ratelimit-scope") == "shared":
                scope = scopes[1]
            else:
                scope = scopes[2]
            rate.defer(scope, max(0.25, delay) if r.status_code == 429 else delay)
        if r.status_code in (401, 403) or (hook and method == "POST" and r.status_code == 404):
            _denied.setdefault(worker, {})[context] = r.status_code
    if h.get("cf-mitigated", "").lower() == "challenge":
        raise DeliveryUnknown("Discord request blocked by challenge; no automatic retry")
    if r.status_code == 429:
        safe = isinstance(body, dict) and rate.number(body.get("retry_after")) is not None
        return False, 429, delay if safe and basis != "backoff" else None, None
    if r.status_code >= 500:
        raise DeliveryUnknown("Discord notification delivery unknown; no automatic retry")
    return 200 <= r.status_code < 300, r.status_code, 0.0, body


def post(token, channel_id, payload, files=None, timeout=15):
    """Return (ok, status, retry_after); None means an unsafe retry hint."""
    ok, status, wait, _ = _request("POST", token, channel_id, payload, files, timeout)
    return ok, status, wait


def create(token, channel_id, payload, timeout=15):
    """POST and return the created message id (for later edits)."""
    ok, status, wait, body = _request("POST", token, channel_id, payload, timeout=timeout)
    if not ok:
        if status == 429 and wait is None:
            raise DeliveryUnknown("Unrecognized Discord creation rejection; no automatic replacement")
        return None
    if not isinstance(body, dict) or not body.get("id"):
        raise DeliveryUnknown("Discord creation acknowledgement missing; no automatic replacement")
    return body["id"]


def patch(token, channel_id, message_id, payload, timeout=15):
    """Edit an acknowledged message on its original route."""
    ok, status, _, _ = _request("PATCH", token, channel_id, payload,
                               timeout=timeout, message_id=message_id)
    return ok, status
