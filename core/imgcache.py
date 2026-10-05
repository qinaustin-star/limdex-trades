"""CDN image bytes, disk-cached by url hash.

Thumbnail/avatar <img> tags point at /api/img?u=<url> instead of the CDN.
First hit downloads the bytes once; every load after that reads a local
file - no per-card round trip to rbxcdn, no re-fetch after app restarts.

Keying on the url (not the item id) is deliberate: the bytes behind a
thumbnail never change, and an expired signed link can never poison the
entry - a url that 403s is simply never written.

warm() pre-fills the cache from a shared 16-wide pool, which is past the
browser's ~6-connection-per-host cap - the page posts the urls it is about
to <img>, and by the time those requests arrive the bytes are on disk.
get() and warm() dedupe through the same _inflight futures, so an <img>
that beats its warmup just waits on the shared download instead of
doubling the fetch.
"""
import concurrent.futures
import hashlib
import os
import threading

import requests

from core import state

CACHE_DIR = "img cache"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/145.0.0.0 Safari/537.36")
_lock = threading.Lock()         # guards the write + _meta update
_if_lock = threading.Lock()      # guards _inflight
_fetcher = None  # tests swap in a fake; production uses requests.get
_pool = concurrent.futures.ThreadPoolExecutor(32,
                                              thread_name_prefix="imgfetch")
_inflight = {}                   # url-hash -> Future from get()/warm()
_meta = {}                       # url-hash -> (path, mimetype-or-None)
_scanned_dir = None              # store dir _meta was built for
_tls = threading.local()         # per-pool-thread Session (keep-alive)


_HOSTS = ("rbxcdn.com", "cdn.discordapp.com")
_EXT_MIME = {".png": "image/png", ".jpg": "image/jpeg",
             ".webp": "image/webp", ".gif": "image/gif"}
_MIME_EXT = {m: e for e, m in _EXT_MIME.items()}


def allowed(url):
    """Only known-CDN urls - anything else makes this an open proxy."""
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    host = url[8:].split("/", 1)[0].split(":", 1)[0].lower()
    return any(host == h or host.endswith("." + h) for h in _HOSTS)


def _key(url):
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]


def _path(url):
    # Legacy/test name: real files carry a real extension (.png etc), the
    # .bin suffix is only the fallback for unrecognised bytes.
    return os.path.join(_dir(), _key(url) + ".bin")


def _dir():
    """Store dir. First call per dir creates it and scans existing files
    into _meta, so hits skip both the makedirs syscall and the exists()
    check. Re-scans when the dir changes (tests swap data_dir per case)."""
    global _scanned_dir
    d = state.store_path(CACHE_DIR)
    if d == _scanned_dir:
        return d
    with _lock:
        if d == _scanned_dir:
            return d
        os.makedirs(d, exist_ok=True)
        _meta.clear()
        for e in os.scandir(d):
            if e.is_file() and not e.name.endswith(".tmp"):
                k, _, ext = e.name.rpartition(".")
                _meta[k] = (e.path, _EXT_MIME.get("." + ext))
        _scanned_dir = d
    return d


def get(url):
    """Local path holding the image bytes, or None on fetch failure."""
    if not allowed(url):
        return None
    _dir()
    key = _key(url)
    hit = _meta.get(key)
    if hit:
        return hit[0]
    # Miss. Shares _inflight with warm(): an <img> racing its warmup waits
    # on the same download instead of fetching twice.
    with _if_lock:
        fut = _inflight.get(key)
        if fut is None:
            fut = _pool.submit(_download, url)
            _inflight[key] = fut
            fut.add_done_callback(lambda f: _drop(key, f))
    try:
        return fut.result(timeout=30)
    except Exception:
        return None


def warm(urls):
    """Pre-fetch urls the page is about to <img>. Returns immediately; the
    pool does the CDN round trips in parallel while the browser asks."""
    if not urls:
        return
    _dir()
    for u in urls:
        if not allowed(u):
            continue
        key = _key(u)
        if key in _meta:
            continue
        with _if_lock:
            if key not in _inflight:
                fut = _pool.submit(_download, u)
                _inflight[key] = fut
                fut.add_done_callback(lambda f, k=key: _drop(k, f))


def _drop(key, fut):
    """Done-callback: pop completed futures so a failed url retries later
    instead of being permanently masked by its own finished entry."""
    with _if_lock:
        if _inflight.get(key) is fut:
            del _inflight[key]


def _fetch(url, **kw):
    """requests.get with keep-alive. A fresh TCP+TLS handshake per image was
    most of the ~300ms miss latency; one Session per pool thread reuses the
    connection to the CDN, cutting repeat fetches to ~100ms."""
    s = getattr(_tls, "s", None)
    if s is None:
        s = _tls.s = requests.Session()
    return s.get(url, **kw)


def _download(url):
    """Fetch + atomic write for one url; returns the local path or None.
    The network fetch stays outside the lock - one global lock serialized
    every cache miss (~1-2s each). Only the write needs guarding, and a
    racing duplicate just gets discarded by os.replace."""
    try:
        r = (_fetcher or _fetch)(
            url, headers={"User-Agent": BROWSER_UA}, timeout=15)
        if r.status_code != 200 or not r.content:
            return None
    except Exception:
        return None
    mime = sniff_bytes(r.content)
    key = _key(url)
    d = _dir()
    with _lock:
        prev = _meta.get(key)
        if prev:
            return prev[0]
        p = os.path.join(d, key + _MIME_EXT.get(mime, ".bin"))
        try:
            tmp = p + f".{os.getpid()}.tmp"
            with open(tmp, "wb") as f:
                f.write(r.content)
            os.replace(tmp, p)
        except Exception:
            return None
        _meta[key] = (p, mime)
        return p


def mimetype(path):
    """Type for a cached file. Real-extension files are free; .bin entries
    pay one magic-byte sniff, then memoize so the file opens once."""
    name = os.path.basename(path)
    key, _, ext = name.rpartition(".")
    hit = _meta.get(key)
    if hit and hit[1]:
        return hit[1]
    mime = _EXT_MIME.get("." + ext) or sniff_mime(path)
    if hit and not hit[1]:
        _meta[key] = (hit[0], mime)
    return mime


def sniff_mime(path):
    """Content type from magic bytes."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
    except OSError:
        return "application/octet-stream"
    return sniff_bytes(head)


def sniff_bytes(data):
    head = bytes(data[:12]) if data else b""
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if head[:2] == b"\xff\xd8":
        return "image/jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "application/octet-stream"
