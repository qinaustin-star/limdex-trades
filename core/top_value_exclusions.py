"""Ordered public leaderboard snapshots, fixed for each trading run."""
import json
import math
from pathlib import Path
import re
import threading
import time

from core import config, state, routility_http

COUNTS = (0, 100, 200, 500, 1000, 2000)
TOP_COUNT = 2000
PAGE_SIZE = 100
TTL_SECONDS = 259200
CACHE_FILE = "routility_top_value_users.json"
_URL = "https://routility.io/api/public/players"
_lock = threading.Lock()
_ID = re.compile(r"[1-9][0-9]*\Z")


class ExclusionsUnavailable(RuntimeError):
    pass


def valid_count(count):
    return type(count) is int and count in COUNTS


def _id(value):
    return type(value) in (str, int) and _ID.fullmatch(str(value)) is not None


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


class TopValueExclusions:
    def __init__(self, *, session=None, clock=None):
        self.session = session
        self.clock = clock or time.time

    def _cached(self, path, count):
        try:
            if path.stat().st_size > 256 * 1024:
                return None
            doc = json.loads(path.read_text(encoding="utf-8"))
            ids = doc["ranked_user_ids"]
            covered, fetched = doc["count"], doc["fetched_at"]
            if (type(doc["schema_version"]) is not int or doc["schema_version"] != 1
                    or doc["source"] != "routility_players_value" or doc["sort"] != "value"
                    or not valid_count(covered) or covered < count
                    or not _finite(fetched) or not 0 <= self.clock() - fetched < TTL_SECONDS
                    or not isinstance(ids, list) or len(ids) != covered
                    or any(type(i) is not str or not _id(i) for i in ids)
                    or len(set(ids)) != covered):
                return None
            return {"ranked_user_ids": tuple(ids), "fetched_at": fetched,
                    "from_cache": True, "persisted": True}
        except (OSError, ValueError, TypeError, KeyError):
            return None

    def cached_ids(self, count):
        """Return a fresh local prefix, or None when a network refresh would be needed."""
        if not valid_count(count):
            return None
        if not count:
            return ()
        doc = self._cached(Path(state.store_path(CACHE_FILE)), count)
        return doc["ranked_user_ids"][:count] if doc else None

    def load(self, count, *, stop_check=lambda: False, progress=None):
        if not valid_count(count):
            raise ExclusionsUnavailable("Choose a supported recipient exclusion count")
        if count == 0:
            return {"ranked_user_ids": (), "fetched_at": None,
                    "from_cache": False, "persisted": False}
        def stopped():
            if stop_check():
                raise ExclusionsUnavailable("Recipient exclusion setup stopped")
        while not _lock.acquire(timeout=0.1):
            stopped()
        owned_session = None
        try:
            stopped()
            path = Path(state.store_path(CACHE_FILE))
            cached = self._cached(path, count)
            if cached:
                stopped()
                return cached
            session = self.session
            if session is None:
                owned_session = session = routility_http.public_session()
            ids = []
            for page in range(count // PAGE_SIZE):
                stopped()
                response = routility_http.get(_URL, session=session,
                    params={"page": page, "limit": PAGE_SIZE, "sort": "value"},
                    stop_check=stop_check)
                doc = response.json()
                if (not isinstance(doc, dict) or type(doc.get("page")) is not int
                        or doc["page"] != page or doc.get("limit") != PAGE_SIZE
                        or type(doc.get("pages")) is not int or doc["pages"] < count // PAGE_SIZE
                        or type(doc.get("total")) is not int or doc["total"] < count
                        or not isinstance(doc.get("players"), list)
                        or len(doc["players"]) != PAGE_SIZE):
                    raise ValueError("Incomplete leaderboard page")
                for row in doc["players"]:
                    if not isinstance(row, dict) or not _id(row.get("id")) or not _finite(row.get("value")):
                        raise ValueError("Invalid leaderboard entry")
                    ids.append(str(row["id"]))
                if len(set(ids)) != len(ids):
                    raise ValueError("Duplicate leaderboard membership")
                if progress:
                    progress(page + 1, count // PAGE_SIZE)
            stopped()
            fetched = self.clock()
            if not _finite(fetched):
                raise ValueError("Invalid fetch timestamp")
            document = {"schema_version": 1, "source": "routility_players_value",
                        "sort": "value", "count": count, "fetched_at": fetched,
                        "ranked_user_ids": ids}
            tmp = Path(config.unique_tmp(str(path), "leaderboard"))
            persisted = False
            try:
                tmp.write_text(json.dumps(document, separators=(",", ":")), encoding="utf-8")
                stopped()
                tmp.replace(path)
                persisted = True
            except OSError:
                pass
            finally:
                tmp.unlink(missing_ok=True)
            stopped()
            return {"ranked_user_ids": tuple(ids), "fetched_at": fetched,
                    "from_cache": False, "persisted": persisted}
        except ExclusionsUnavailable:
            raise
        except Exception as exc:
            raise ExclusionsUnavailable("Recipient list unavailable; try again before starting") from exc
        finally:
            if owned_session is not None:
                owned_session.close()
            _lock.release()
