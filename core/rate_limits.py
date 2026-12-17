"""Provider-specific timing, not an HTTP retry policy."""
from email.utils import parsedate_to_datetime
import math
import random
import threading
import time

_deadlines = {}
_lock = threading.Lock()


def number(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) and value >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def headers_of(headers):
    try:
        return {str(k).lower(): str(v) for k, v in headers.items()}
    except (AttributeError, TypeError, ValueError):
        return {}


def _date(value):
    try:
        return parsedate_to_datetime(value).timestamp()
    except (TypeError, ValueError, OverflowError, AttributeError):
        return None


def _numbers(value):
    return [n for part in str(value).split(",")
            if (n := number(part.split(";")[0].strip())) is not None]


def server_time(headers, wall_now=None):
    """Estimate the response time from normalized headers, allowing for clock skew."""
    server = _date(headers.get("date"))
    if server is not None:
        return server + (number(headers.get("age")) or 0)
    return time.time() if wall_now is None else wall_now


def backoff(base, attempt):
    ceiling = min(60.0, base * 2 ** min(max(0, attempt), 10))
    return random.uniform(ceiling / 2, ceiling)


def retry_after(headers, *, wall_now=None):
    """Read Retry-After independently of the response status."""
    h = headers_of(headers)
    raw = h.get("retry-after")
    delay = number(raw)
    if delay is None and (date := _date(raw)) is not None:
        delay = max(0, date - server_time(h, wall_now))
    return delay


def rate_delay(profile, status, headers, body=None, *, wall_now=None, fallback_delay=2):
    h = headers_of(headers)
    if h.get("cf-mitigated", "").lower() == "challenge":
        return None, "challenge"
    exhausted = any(n == 0 for n in _numbers(h.get("x-ratelimit-remaining", "")))
    if status not in (429, 503) and not (200 <= status < 300 and exhausted):
        return None, ""
    origin = server_time(h, wall_now)
    hints = []
    delay = retry_after(h, wall_now=origin)
    if delay is not None:
        hints.append(delay)
    if profile == "discord" and isinstance(body, dict):
        if (delay := number(body.get("retry_after"))) is not None:
            hints.append(delay)
    if hints:
        return max(hints), "retry_after"
    reset = _numbers(h.get("x-ratelimit-reset", ""))
    if profile == "discord":
        after = _numbers(h.get("x-ratelimit-reset-after", ""))
        reset = after or [max(0, n - origin) for n in reset]
    elif profile == "rolimons_web":
        reset = [max(0, n - origin) for n in reset]
    elif profile != "roblox_open_cloud":
        reset = []
    if reset:
        return max(reset), "reset"
    if status in (429, 503):
        return number(fallback_delay), "backoff"
    return None, ""


def defer(scope, delay):
    delay = number(delay)
    if delay is None:
        return
    deadline = time.monotonic() + delay
    if not math.isfinite(deadline):
        raise ValueError("rate deadline cannot be represented")
    with _lock:
        _deadlines[scope] = max(_deadlines.get(scope, 0), deadline)


def remaining(scope):
    with _lock:
        left = _deadlines.get(scope, 0) - time.monotonic()
        if left <= 0:
            _deadlines.pop(scope, None)
        return max(0, left)


def wait_ready(scope, *, stop_check=lambda: False, sleep=time.sleep):
    while not stop_check():
        left = remaining(scope)
        if left <= 0:
            return True
        sleep(min(left, 0.5))
    return False
