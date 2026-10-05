"""CDN image bytes, disk-cached by url hash.

Thumbnail/avatar <img> tags point at /api/img?u=<url> instead of the CDN.
First hit downloads the bytes once; every load after that reads a local
file - no per-card round trip to rbxcdn, no re-fetch after app restarts.

Keying on the url (not the item id) is deliberate: the bytes behind a
thumbnail never change, and an expired signed link can never poison the
entry - a url that 403s is simply never written.
"""
import hashlib
import os
import threading

import requests

from core import state

CACHE_DIR = "img cache"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/145.0.0.0 Safari/537.36")
_lock = threading.Lock()
_fetcher = None  # tests swap in a fake; production uses requests.get


_HOSTS = ("rbxcdn.com", "cdn.discordapp.com")


def allowed(url):
    """Only known-CDN urls - anything else makes this an open proxy."""
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    host = url[8:].split("/", 1)[0].split(":", 1)[0].lower()
    return any(host == h or host.endswith("." + h) for h in _HOSTS)


def _path(url):
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
    d = state.store_path(CACHE_DIR)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, key + ".bin")


def get(url):
    """Local path holding the image bytes, or None on fetch failure."""
    if not allowed(url):
        return None
    p = _path(url)
    if os.path.exists(p):
        return p
    # The fetch stays outside the lock - one global lock serialized every
    # cache miss, so a fresh grid downloaded images one at a time (~1-2s
    # each). Only the write needs guarding, and os.replace makes a racing
    # duplicate harmless anyway.
    try:
        r = (_fetcher or requests.get)(
            url, headers={"User-Agent": BROWSER_UA}, timeout=15)
        if r.status_code != 200 or not r.content:
            return None
    except Exception:
        return None
    with _lock:
        if os.path.exists(p):
            return p
        try:
            tmp = p + f".{os.getpid()}.tmp"
            with open(tmp, "wb") as f:
                f.write(r.content)
            os.replace(tmp, p)
        except Exception:
            return None
    return p


def sniff_mime(path):
    """Content type from magic bytes - the .bin cache stores raw bodies."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
    except OSError:
        return "application/octet-stream"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if head[:2] == b"\xff\xd8":
        return "image/jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "application/octet-stream"
