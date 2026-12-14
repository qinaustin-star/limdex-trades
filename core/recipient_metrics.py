"""Run-scoped recipient decisions from public Rolimon's player info."""
from collections import deque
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
_FALLBACK_SECONDS = 60
# Successful responses can show a much larger quota than the separate
# 40-request burst limit. Leave headroom for timing jitter at both ends.
_WINDOW_SECONDS = 61
_WINDOW_STARTS = 38
_RATE_RETRIES = 2
CACHE_NAME = "recipient_profiles_v1.json"
MAX_INTEGER = (1 << 53) - 1
FIELDS = ("inventory_value", "trade_ads")
BOUNDS = tuple(f"{side}_{field}" for field in FIELDS for side in ("min", "max"))
KEYS = frozenset((*BOUNDS, "include_unknown_recipients"))
_ID = re.compile(r"[1-9][0-9]{0,18}")
_UNAVAILABLE = "Rolimon’s player data unavailable. Try preparing again later."


class MetricsError(ValueError):
    """Safe for the UI. Do not include player IDs, raw responses or paths."""


class _RateLimited(MetricsError):
    """The server deferred this lookup. No recipient decision was made."""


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
    return _RateLimited("Rolimon’s player lookup paused." + retry)


class _ProfileBudget:
    """One allowance for all matching groups and preparations in this process."""

    def __init__(self):
        self._condition = threading.Condition()
        self._completed = deque()
        self._probe_after_limit = False
        self._active = 0
        self._left = None
        self._until = 0
        self._has_reset = False
        self._parallel = False

    def acquire(self, check_running, on_wait=None):
        with self._condition:
            while True:
                check_running()
                now = time.monotonic()
                while self._completed and self._completed[0] + _WINDOW_SECONDS <= now:
                    self._completed.popleft()
                delay = rate.remaining(SCOPE)
                if len(self._completed) + self._active >= _WINDOW_STARTS:
                    delay = max(delay, self._completed[0] + _WINDOW_SECONDS - now)
                if self._left == 0:
                    delay = max(delay, self._until - now)
                if delay > 0:
                    if on_wait:
                        on_wait(now + delay)
                    self._condition.wait(min(delay, 0.1))
                    continue
                if now >= self._until or self._probe_after_limit:
                    # Drain old responses and use one real cache miss as the
                    # probe. A short 429 must not refill the longer quota.
                    if self._active:
                        self._condition.wait(0.1)
                        continue
                    if now >= self._until:
                        self._left = None
                        self._has_reset = False
                    self._parallel = self._probe_after_limit = False
                if self._active < (WORKERS if self._parallel else 1):
                    break
                self._condition.wait(0.1)
            self._active += 1
            if self._left is not None:
                self._left -= 1

    def finish(self, response):
        with self._condition:
            self._active -= 1
            # Hold each slot from reservation through 61 seconds after the
            # attempt. A delayed worker cannot dispatch late and then free
            # its slot too early, even when responses arrive out of order.
            self._completed.append(time.monotonic())
            try:
                if response is not None and response.status_code in (200, 404):
                    self._observe(rate.headers_of(response.headers))
                elif response is not None and response.status_code == 429:
                    self._probe_after_limit = True
            finally:
                self._condition.notify_all()

    def _observe(self, headers):
        now = time.monotonic()
        cached = (headers.get("cf-cache-status", "").upper() in {"HIT", "STALE", "UPDATING"}
                  or (rate.number(headers.get("age")) or 0) > 0)
        reset = rate.number(headers.get("x-ratelimit-reset"))
        if reset is not None and (not self._has_reset or (not cached and not self._parallel)):
            seconds = reset - rate.server_time(headers)
            if seconds > 0:
                self._has_reset = True
                self._until = now + seconds
        if not self._has_reset and self._until <= now:
            # A missing reset is not evidence of a per-minute limit. Recheck
            # with one request after the same fallback used for a headerless 429.
            self._until = now + _FALLBACK_SECONDS

        # Responses can arrive out of order or carry old CDN counters. A
        # response can reduce the current allowance, never refill it. Each
        # request, including a retry, already reserved a slot before dispatch.
        remaining = rate.number(headers.get("x-ratelimit-remaining"))
        limit = rate.number(headers.get("x-ratelimit-limit"))
        # Require an uncached counter before allowing concurrent starts.
        # A cached reply may describe a different client's quota.
        if not cached and remaining is not None:
            self._parallel = True
        if limit is not None:
            maximum = max(0, int(limit) - 1)
            remaining = maximum if remaining is None else min(maximum, remaining)
        if remaining is not None and (self._left is None or remaining < self._left):
            # An unexpected drop can reflect another client spending quota.
            # Outstanding requests may not yet be in the server's count.
            self._left = max(0, int(remaining) - self._active)


_budget = _ProfileBudget()


def _parse(response):
    status = response.status_code
    headers = rate.headers_of(response.headers)
    delay, reason = rate.rate_delay("rolimons_web", status, headers, fallback_delay=_FALLBACK_SECONDS)
    if reason == "challenge":
        raise MetricsError(_UNAVAILABLE)
    if delay is None and headers.get("x-ratelimit-remaining", "").strip() == "0":
        delay = _FALLBACK_SECONDS
    if delay is not None:
        rate.defer(SCOPE, max(1, delay))
    if status == 429:
        raise _cooldown_error()
    if status not in (200, 404):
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

    def __init__(self, filters, stop_check, *, cache_only=False):
        validate(filters)
        self._bounds = []
        for i, key in enumerate(FIELDS):
            low, high = filters.get("min_" + key), filters.get("max_" + key)
            if low is not None or high is not None:
                self._bounds.append((i, low, high))
        self._allow_missing = filters.get("include_unknown_recipients", False)
        # With missing data allowed, a range covering every representable
        # value cannot reject anyone. Still record the exact prepared IDs.
        self._needs_data = not self._allow_missing or any(
            low not in (None, 0) or high not in (None, MAX_INTEGER)
            for _, low, high in self._bounds)
        self._stopped = stop_check
        self._cache_only = cache_only
        self._path = Path(state.store_path(CACHE_NAME))
        self._cache = _read_cache(self._path, time.time()) if self._needs_data else {}
        self._local = threading.local()
        self._sessions = []
        self._lock = threading.Lock()
        self._requests = {}
        self._decisions = {}
        self._failure = None
        self._waiting_until = 0
        self.fetched = 0
        self.saved = True

    @property
    def checked(self):
        return len(self._decisions)

    @property
    def cached(self):
        return self.checked - self.fetched if self._needs_data else 0

    def _waiting(self, deadline):
        # Called under the budget lock only for actual cache misses.
        self._waiting_until = deadline

    @property
    def waiting_seconds(self):
        if self._failure or self._stopped():
            return 0
        return max(0, math.ceil(self._waiting_until - time.monotonic()))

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
        disconnects = rejections = 0
        while True:
            session.cookies.clear()
            response = None
            _budget.acquire(self.check_running, self._waiting)
            try:
                response = session.get(PLAYER_URL + uid, timeout=(2.5, 4), allow_redirects=False)
                return _parse(response)
            except _RateLimited:
                # Rejoin the shared queue after a 429, keeping this ID pending.
                if rejections >= _RATE_RETRIES:
                    raise
                rejections += 1
            except (requests.ConnectionError, requests.Timeout):
                # A reused socket can close between groups. Retry a read once.
                if disconnects:
                    raise MetricsError(_UNAVAILABLE) from None
                disconnects += 1
            except requests.RequestException:
                raise MetricsError(_UNAVAILABLE) from None
            finally:
                _budget.finish(response)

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
            if not self._needs_data:
                self._decisions[uid] = True
                return True
            if uid in self._cache:
                self._decisions[uid] = self._matches(self._cache[uid][1:])
                return self._decisions[uid]
            if self._cache_only:
                return None
            if uid not in self._requests:
                self._requests[uid] = self._pool.submit(self._resolve, uid)
            return self._requests[uid]

    def select(self, user_ids, limit=None, *, on_match=None):
        """Take the first eligible IDs in input order, without over-fetching the cap."""
        pending = {}
        selected = set()
        seen = set()
        ids = iter(user_ids)
        exhausted = False
        unresolved = 0
        def accept(uid):
            selected.add(uid)
            if on_match:
                on_match(uid)
        while True:
            self.check_running()
            # Reserve one slot for every outstanding request. A late response
            # never loses its place to a faster or cached user further down.
            while (not exhausted and len(pending) < WORKERS
                   and (limit is None or len(selected) + len(pending) + unresolved < limit)):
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
                    accept(uid)
                elif decision is None:
                    # An uncached earlier player might pass during preparation.
                    # Reserve its place so the local preview never overfills.
                    unresolved += 1
                elif decision is not False:
                    pending[decision] = uid
            if not pending:
                return selected
            done, _ = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
            for task in done:
                uid = pending.pop(task)
                if task.result():
                    accept(uid)
