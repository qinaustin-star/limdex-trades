"""Run-scoped recipient decisions from public Rolimon's player info."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import json
import math
from pathlib import Path
import re
import threading
import time

import requests

from core import rate_limits as rate, state

PLAYER_URL = "https://api.rolimons.com/players/v1/playerinfo/"
SCOPE = ("rolimons_playerinfo",)
WORKERS = 8
CACHE_SECONDS = 30 * 60
CACHE_NAME = "recipient_profiles_v1.json"
MAX_INTEGER = (1 << 53) - 1
FIELDS = ("inventory_value", "trade_ads")
BOUNDS = tuple(f"{side}_{field}" for field in FIELDS for side in ("min", "max"))
KEYS = frozenset((*BOUNDS, "include_unknown_recipients"))
_ID = re.compile(r"[1-9][0-9]{0,18}")
_UNAVAILABLE = "Rolimon’s player data unavailable. Try preparing again later."


class MetricsError(ValueError):
    """Safe for the UI. Do not include player IDs, raw responses or paths."""


def validate(filters):
    if type(filters.get("include_unknown_recipients", False)) is not bool:
        raise MetricsError("The missing recipient data option must be on or off.")
    for field in FIELDS:
        low, high = filters.get("min_" + field), filters.get("max_" + field)
        for value in (low, high):
            if value is not None and not _number(value):
                raise MetricsError("Recipient limits must be non-negative whole numbers or blank.")
        if low is not None and high is not None and low > high:
            raise MetricsError(f"Minimum {field.replace('_', ' ')} cannot exceed the maximum.")


def _number(value):
    return type(value) is int and 0 <= value <= MAX_INTEGER


def enabled(filters):
    return any(filters.get(key) is not None for key in BOUNDS)


def _read_cache(path, now):
    try:
        if path.stat().st_size > 1024 * 1024:
            return {}
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(rows, dict):
        return {}
    return {uid: row for uid, row in rows.items()
            if _ID.fullmatch(uid) and isinstance(row, list) and len(row) == 3
            and _number(row[0]) and 0 <= now - row[0] < CACHE_SECONDS
            and all(v is None or _number(v) for v in row[1:])}


def _cooldown_error():
    seconds = math.ceil(rate.remaining(SCOPE))
    retry = f" Retry in {seconds} seconds." if seconds else " Try preparing again later."
    return MetricsError("Rolimon’s player lookup paused." + retry)


def _parse(response):
    status = response.status_code
    headers = rate.headers_of(response.headers)
    delay, reason = rate.rate_delay("rolimons_web", status, headers, fallback_delay=60)
    if delay is None and headers.get("x-ratelimit-remaining", "").strip() == "0":
        delay = 60
    if delay is not None:
        rate.defer(SCOPE, max(1, delay))
    if status == 429:
        raise _cooldown_error()
    if reason == "challenge" or status not in (200, 404):
        raise MetricsError(_UNAVAILABLE)
    try:
        doc = response.json()
    except ValueError:
        raise MetricsError(_UNAVAILABLE) from None
    if not isinstance(doc, dict):
        raise MetricsError(_UNAVAILABLE)
    if status == 404 and doc.get("success") is False and doc.get("code") == 1:
        return None, None
    if (status != 200 or doc.get("success") is not True
            or not ("value" in doc or "num_trade_ads" in doc)):
        raise MetricsError(_UNAVAILABLE)
    # A stale private inventory value must never be counted as a known zero.
    value = None if doc.get("privacy_enabled") else doc.get("value")
    ads = doc.get("num_trade_ads")
    if any(x is not None and not _number(x) for x in (value, ads)):
        raise MetricsError(_UNAVAILABLE)
    return value, ads


class RecipientProfiles:
    """Share cached results and in-flight requests across all matching groups."""

    def __init__(self, filters, stop_check):
        validate(filters)
        self._bounds = []
        for i, key in enumerate(FIELDS):
            low, high = filters.get("min_" + key), filters.get("max_" + key)
            if low is not None or high is not None:
                self._bounds.append((i, low, high))
        self._allow_missing = filters.get("include_unknown_recipients", False)
        self._stopped = stop_check
        self._path = Path(state.store_path(CACHE_NAME))
        self._cache = _read_cache(self._path, time.time())
        self._local = threading.local()
        self._sessions = []
        self._lock = threading.Lock()
        self._requests = {}
        self._decisions = {}
        self._failure = None
        self.fetched = 0
        self.saved = True

    @property
    def checked(self):
        return len(self._decisions)

    def excluded(self, user_id):
        # Sending never performs I/O or admits an unchecked recipient.
        return self._failure is not None or not self._decisions.get(str(user_id), False)

    def __enter__(self):
        self._pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="player-info")
        return self

    def __exit__(self, exc_type, *_):
        if exc_type:
            self._failure = self._failure or _UNAVAILABLE
        self._pool.shutdown(wait=True, cancel_futures=True)
        for session in self._sessions:
            session.close()
        if self.fetched:
            # Cache only timestamp and the two metrics. Never store raw profiles.
            try:
                latest = sorted(self._cache, key=lambda k: self._cache[k][0], reverse=True)[:5000]
                state._write_atomic(str(self._path), {uid: self._cache[uid] for uid in latest})
            except OSError:
                self.saved = False

    def _fetch(self, uid):
        # Each worker reuses one anonymous connection, separate from app sessions.
        if not hasattr(self._local, "session"):
            session = self._local.session = requests.Session()
            session.trust_env = False
            session.headers["User-Agent"] = "TradingEcosystem/1.0"
            self._sessions.append(session)
        session = self._local.session
        for attempt in range(2):
            self.check_running()
            if rate.remaining(SCOPE):
                raise _cooldown_error()
            session.cookies.clear()
            try:
                response = session.get(PLAYER_URL + uid, timeout=(2.5, 4), allow_redirects=False)
                break
            except (requests.ConnectionError, requests.Timeout):
                # A reused socket can close between groups. Retry a read once,
                # never a provider rejection or rate-limited response.
                if attempt:
                    raise MetricsError(_UNAVAILABLE) from None
            except requests.RequestException:
                raise MetricsError(_UNAVAILABLE) from None
        return _parse(response)

    def _matches(self, values):
        for index, low, high in self._bounds:
            value = values[index]
            if value is None:
                if not self._allow_missing:
                    return False
            elif (low is not None and value < low) or (high is not None and value > high):
                return False
        return True

    def check_running(self):
        if self._stopped():
            raise MetricsError("Recipient lookup stopped.")
        if self._failure:
            raise MetricsError(self._failure)

    def _resolve(self, uid):
        self.check_running()
        try:
            values = self._fetch(uid)
        except MetricsError as exc:
            with self._lock:
                self._failure = self._failure or str(exc)
            raise
        with self._lock:
            self.fetched += 1
            self._cache[uid] = [int(time.time()), *values]
            self._decisions[uid] = self._matches(values)
            self._requests.pop(uid)
            return self._decisions[uid]

    def _decision(self, uid):
        # A lookup may belong to several simultaneous intersections. Keep
        # network I/O outside this lock and share a single future for each ID.
        with self._lock:
            if uid in self._decisions:
                return self._decisions[uid]
            if uid in self._cache:
                self._decisions[uid] = self._matches(self._cache[uid][1:])
                return self._decisions[uid]
            if uid not in self._requests:
                self._requests[uid] = self._pool.submit(self._resolve, uid)
            return self._requests[uid]

    def select(self, user_ids, limit=None):
        """Take the first eligible IDs in input order, without over-fetching the cap."""
        pending = {}
        selected = set()
        seen = set()
        ids = iter(user_ids)
        exhausted = False
        while True:
            self.check_running()
            # Reserve one slot for every outstanding request. A late response
            # never loses its place to a faster or cached user further down.
            while (not exhausted and len(pending) < WORKERS
                   and (limit is None or len(selected) + len(pending) < limit)):
                try:
                    uid = str(next(ids))
                except StopIteration:
                    exhausted = True
                    break
                if uid in seen or not _ID.fullmatch(uid):
                    continue
                seen.add(uid)
                decision = self._decision(uid)
                if decision is True:
                    selected.add(uid)
                elif decision is not False:
                    pending[decision] = uid
            if not pending:
                return selected
            done, _ = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
            for task in done:
                uid = pending.pop(task)
                if task.result():
                    selected.add(uid)
