"""Discord bot REST posting: channel-id based, renders components + attachments."""
import json

import requests

API = "https://discord.com/api/v10"


def post(token, channel_id, payload, files=None, timeout=15):
    """POST /channels/{id}/messages. Returns (ok, status, retry_after)."""
    h = {"Authorization": f"Bot {token}"}
    url = f"{API}/channels/{channel_id}/messages"
    if files:
        r = requests.post(url, headers=h, data={"payload_json": json.dumps(payload)},
                          files=files, timeout=timeout)
    else:
        r = requests.post(url, headers=h, json=payload, timeout=timeout)
    wait = 0.0
    if r.status_code == 429:
        try:
            wait = float(r.json().get("retry_after", 2.0))
        except (ValueError, TypeError, AttributeError):
            wait = 2.0
    return r.ok, r.status_code, wait


def create(token, channel_id, payload, timeout=15):
    """POST and return the created message id (for later edits)."""
    url = f"{API}/channels/{channel_id}/messages"
    r = requests.post(url, headers={"Authorization": f"Bot {token}"},
                      params={"wait": "true"}, json=payload, timeout=timeout)
    return r.json().get("id") if r.ok else None


def patch(token, channel_id, message_id, payload, timeout=15):
    """PATCH /channels/{id}/messages/{id} - edit an existing bot message."""
    url = f"{API}/channels/{channel_id}/messages/{message_id}"
    r = requests.patch(url, headers={"Authorization": f"Bot {token}"},
                       json=payload, timeout=timeout)
    return r.ok, r.status_code
