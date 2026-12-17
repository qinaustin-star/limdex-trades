"""Cookie-free public reads sharing one process-wide admission budget."""
from collections import deque
import threading
import time
from urllib.parse import urlsplit

import requests
from core import rate_limits as rate
from core.updates import VERSION

USER_AGENT = f"Limdex-Trades/{VERSION}"

_URLS = {"https://routility.io/api/public/items",
         "https://routility.io/api/public/players"}
_SCOPE = ("routility_public",)
_starts = deque()
_lock = threading.Lock()


class RoutilityRequestError(RuntimeError):
    pass


class RoutilityRequestStopped(RoutilityRequestError):
    pass


def public_session():
    session = requests.Session()
    session.trust_env = False
    session.headers.clear()
    session.headers["User-Agent"] = USER_AGENT
    session.cookies.clear()
    return session


def _admit(stop_check):
    while not stop_check():
        if not rate.wait_ready(_SCOPE, stop_check=stop_check, sleep=time.sleep):
            break
        with _lock:
            now = time.monotonic()
            while _starts and now - _starts[0] >= 60:
                _starts.popleft()
            if len(_starts) < 90:
                _starts.append(now)
                return
            delay = max(0, _starts[0] + 60 - now)
        rate.defer(_SCOPE, delay)
    raise RoutilityRequestStopped("RoUtility request stopped")


def get(url, *, session, params=None, stop_check=lambda: False, attempts=3):
    if url not in _URLS:
        raise RoutilityRequestError("Unsupported RoUtility public endpoint")
    for attempt in range(min(3, max(1, attempts))):
        _admit(stop_check)
        if stop_check():
            raise RoutilityRequestStopped("RoUtility request stopped")
        session.trust_env = False
        cookies = getattr(session, "cookies", None)
        if cookies is not None:
            cookies.clear()
        try:
            response = session.get(
                url, params=params, timeout=(5, 20), allow_redirects=False,
                headers={"User-Agent": USER_AGENT,
                         "Cookie": "", "Authorization": None}, auth=())
        except requests.RequestException:
            rate.defer(_SCOPE, rate.backoff(2, attempt))
            continue
        h = rate.headers_of(getattr(response, "headers", {}))
        if h.get("cf-mitigated", "").lower() == "challenge":
            raise RoutilityRequestError("RoUtility requires an access challenge")
        final = urlsplit(response.url)
        if f"{final.scheme}://{final.netloc}{final.path}" != url:
            raise RoutilityRequestError("Unexpected RoUtility response destination")
        status = response.status_code
        delay, _ = rate.rate_delay("retry_after_only", status, h,
                                  fallback_delay=rate.backoff(2, attempt))
        if status == 200 and h.get("x-ratelimit-remaining", "").strip() == "0":
            delay = 60 if delay is None else delay
        if delay is not None:
            rate.defer(_SCOPE, max(0.25, delay))
        if status == 200:
            return response
        if status not in (429, 500, 502, 503, 504):
            raise RoutilityRequestError(f"RoUtility public request rejected (HTTP {status})")
        if delay is None:
            rate.defer(_SCOPE, rate.backoff(2, attempt))
    raise RoutilityRequestError("RoUtility public request failed after three attempts")
