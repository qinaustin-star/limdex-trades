"""Local RoUtility pricing classification and catalog access."""

import json
import re
import threading
import time
from decimal import Decimal, InvalidOperation

from core import routility_http


_ID = re.compile(r"[1-9][0-9]*\Z")
_CATALOG_URL = "https://routility.io/api/public/items"


class RoutilityUnavailable(RuntimeError):
    """No safe RoUtility data is available for the requested operation."""


class RoutilityData:
    def __init__(self, *, session=None, clock=None):
        self.session = session or routility_http.public_session()
        self.session.headers.clear()
        self.session.headers.update({"User-Agent": routility_http.USER_AGENT})
        self.session.cookies.clear()
        self.clock = clock or time.time
        self._revision = 0
        self._cache = None
        self._cache_lock = threading.Lock()

    @staticmethod
    def _valid_id(value):
        return isinstance(value, str) and _ID.fullmatch(value) is not None

    @staticmethod
    def _positive_money(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            amount = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None
        return amount if amount.is_finite() and amount > 0 else None

    def _fetch_catalog(self, *, stop_check=lambda: False):
        try:
            response = routility_http.get(
                _CATALOG_URL, session=self.session, stop_check=stop_check)
            if response.status_code != 200 or response.url != _CATALOG_URL:
                raise ValueError("unexpected catalog response")
            payload = json.loads(
                response.text,
                parse_float=Decimal,
                parse_constant=lambda value: (_ for _ in ()).throw(
                    ValueError(f"invalid number {value}")),
            )
            if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
                raise ValueError("invalid catalog document")
            items = {}
            for row in payload["items"]:
                if not isinstance(row, dict):
                    continue
                item_id = str(row.get("id", ""))
                if not self._valid_id(item_id):
                    continue
                source_id = item_id
                bundle_id = row.get("bundleId")
                if bundle_id is not None:
                    bundle_id = str(bundle_id)
                    if not self._valid_id(bundle_id):
                        continue
                    item_id = bundle_id
                previous = items.get(item_id)
                if previous and (previous["source_id"], previous["bundleId"]) != (source_id, bundle_id):
                    raise ValueError("RoUtility item identity collision")
                items[item_id] = {
                    "id": item_id,
                    "source_id": source_id,
                    "bundleId": bundle_id,
                    "name": row.get("name") if isinstance(row.get("name"), str) else "",
                    "acr": row.get("acr") if isinstance(row.get("acr"), str) else "",
                    "value": self._positive_money(row.get("value")),
                    "usd": self._positive_money(row.get("usd")),
                    "priceBasis": row.get("priceBasis")
                    if row.get("priceBasis") in ("usd", "rap") else None,
                    "rap": self._positive_money(row.get("rap")),
                    "bestPrice": self._positive_money(row.get("bestPrice")),
                    "copies": row.get("copies"),
                    "premiumCopies": row.get("premiumCopies"),
                    "type": row.get("type"),
                    "thumb": row.get("thumb"),
                    "demand": row.get("demand"),
                    "trend": row.get("trend"),
                    "rare": row.get("rare"),
                    "ultra": row.get("ultra"),
                }
                for flag in ("projected", "hyped", "hoarded", "rare", "ultra"):
                    items[item_id][flag] = row.get(flag) if type(row.get(flag)) is bool else None
            return {"items": items, "fetched_at": self.clock(),
                    "revision": self._revision + 1, "stale": False}
        except Exception as exc:
            raise RoutilityUnavailable(f"RoUtility catalog unavailable: {exc}") from exc

    def catalog(self, *, for_generation=False, stop_check=lambda: False):
        while not self._cache_lock.acquire(timeout=0.1):
            if stop_check():
                raise RoutilityUnavailable("RoUtility catalog request stopped")
        try:
            if stop_check():
                raise RoutilityUnavailable("RoUtility catalog request stopped")
            now = self.clock()
            if self._cache and now - self._cache["fetched_at"] < 60:
                return self._catalog_copy(self._cache, stale=False)
            try:
                fresh = self._fetch_catalog(stop_check=stop_check)
            except RoutilityUnavailable:
                if (stop_check() or for_generation or not self._cache
                        or now - self._cache["fetched_at"] > 300):
                    raise
                return self._catalog_copy(self._cache, stale=True)
            self._revision = fresh["revision"]
            self._cache = fresh
            return self._catalog_copy(fresh, stale=False)
        finally:
            self._cache_lock.release()

    @staticmethod
    def _catalog_copy(catalog, *, stale):
        return {
            **catalog,
            "stale": stale,
            "items": {item_id: dict(row) for item_id, row in catalog["items"].items()},
        }
