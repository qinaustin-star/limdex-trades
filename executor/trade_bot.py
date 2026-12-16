r"""Trade executor - parity port of Trade Bot Main.py run pipeline.

Structural diffs only (per plan):
- trade groups come from the LOCAL store (core.state.load_trade_groups), not Google Sheets
- sharking mode excluded entirely (user decision)
- users.txt written under the app data dir
- background-thread wrapper (start/stop/status) for the WebUI
- dry_run flag short-circuits real sends for QA
"""
import hashlib
import json
import os
import re
import threading
import time
import traceback
from uuid import uuid4
from copy import deepcopy
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime

from core import discord_connect, recipient_metrics, state
from core import rate_limits as rate
from core.top_value_exclusions import TopValueExclusions, valid_count
from core.naming import parse_trade_group


class TradeBotService:
    def __init__(self, client, cfg, log_fn=print):
        self.client = client
        self.cfg = cfg
        self.log = log_fn

        tl = cfg["trading_limits"]
        self.only_one_trade_per_tradegroup = bool(tl.get("only_one_trade_per_tradegroup", True))
        self.default_max_trades = tl.get("max_trades_sent")
        self.max_trades_from_file = bool(tl.get("max_trades_from_file", False))
        d = cfg["delays"]
        self.start_time_delay_minutes = d.get("start_time_delay_minutes", 0)
        self.delay_between_trade_types = d.get("between_trade_types_seconds", 1)
        self.delay_between_users = d.get("between_users_seconds", 5)
        self.disable_startup_warnings = bool(d.get("disable_startup_warnings", False))
        f = cfg["filters"]
        self.owned_min_days = f.get("owned_since_min_days", 2)
        self.owned_max_days = f.get("owned_since_max_days", 900)
        self.last_online_days = f.get("last_online_max_days", 140)
        self.bot_token = cfg.get("discord", {}).get("bot_token", "")
        self.bot_channel = cfg.get("discord", {}).get("channel_id", "")
        self._pricing_context_by_group = {}
        self._top_value_exclusion_count = f.get("exclude_top_value_count", 0)
        self._excluded_user_ids = frozenset()
        self._recipient_exclusions_ready = (self._top_value_exclusion_count == 0
                                            and not recipient_metrics.enabled(f))
        self._profiles = None

        self._send_started_at = None
        self.last_user_priority = None
        self._partial_users = {}
        self._preview_revision = 0
        self._warm_owners = {}
        self.item_names_cache = self._load_names_cache()
        self.user_ccids = {}
        self.ccid_on_hold_blacklist = set()
        self._own_ccids = set()   # str ccids we own (2a parking filter)
        self._ccid_asset = {}     # str ccid -> asset id (park log naming)
        self.owners_memory_cache = {}
        self.your_user_id = None
        self.sent_trades = {}
        # per-run UAID->CCID target inventory cache (mapping never changes
        # within a run; users with several trade types would otherwise be
        # re-fetched per type)
        self._target_inv_cache = {}
        self._owners_hit_logged = set()  # log each cached-owner item once per run

        # background-thread plumbing
        self._thread = None
        self._start_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._review_event = threading.Event()
        self._review_required = False
        self._prepared_guard = None
        self._status = {"running": False, "started_at": None,
                        "trades_sent": 0, "last_error": None,
                        "preparing": False, "awaiting_review": False}
        self.log_ref = None  # injected list of log lines (webui); failed rows point into it

        # send-cards UI state (read by jobs_snapshot; mutated only in run())
        self._cells_lock = threading.Lock()
        self._cells = []          # ordered candidate cards
        self._recipes = {}        # frozen display recipes, keyed by trade name
        self._avatars = {}        # str(user_id) -> headshot url
        self._avatar_upto = 0     # users covered by fetched avatar chunks
        self._phase = "idle"      # idle|setup|searching|waiting|ready|sending|done
        self._summary = ""
        self._preparation = {"stage": "setup", "completed": 0, "total": 0}
        self._modal = None        # pending UI warning popup (see _open_modal)
        self._report = []         # per-group run report (built at phase=done)

        # live Discord status: one webhook message, edited in place as the
        # run progresses instead of a new message per milestone
        self._live_msg_id = None
        self._live_creation_uncertain = False
        self._live_last = 0.0     # last webhook write (rate-limit throttle)
        self._live_title = ""
        self._live_desc = ""
        self._live_color = 0x3498DB
        self._live_candidates = 0

    # ---------- startup warning popup (8h hold/cap warnings) ----------
    def _open_modal(self, kind, hold_wait_min=None, cap_wait_min=None,
                    cap_fit=None):
        """Open (or update) the warning modal. No-op when warnings are
        disabled - run() auto-resolves those cases without asking."""
        if self.disable_startup_warnings:
            return
        with self._cells_lock:
            m = self._modal
            if m and m.get("kind") == kind:
                if hold_wait_min is not None:
                    m["hold_wait_min"] = hold_wait_min
                if cap_wait_min is not None:
                    m["cap_wait_min"] = cap_wait_min
                if cap_fit is not None:
                    m["cap_fit"] = cap_fit
                return
            if m:
                return  # never clobber an unanswered popup
            self._modal = {"kind": kind, "hold_wait_min": hold_wait_min,
                           "cap_wait_min": cap_wait_min, "cap_fit": cap_fit,
                           "can_wait": True,
                           "event": threading.Event(), "answer": None}

    def _modal_open(self):
        with self._cells_lock:
            return self._modal is not None

    def resolve_modal(self, answer):
        """UI answered the popup (proceed|wait|cancel). The modal stays open
        internally until the bot thread consumes the answer via
        _await_modal_answer (resolves the user-answered-during-candidates
        race); the snapshot hides answered modals. False when nothing pending."""
        with self._cells_lock:
            m = self._modal
            if not m or m.get("answer"):
                return False
            m["answer"] = str(answer or "cancel")
            m["event"].set()
        return True

    def _await_modal_answer(self):
        """Block until the UI answers the open modal. Stop requests resolve to
        'cancel' so the button never appears dead."""
        with self._cells_lock:
            m = self._modal
        if not m:
            return "proceed"
        while not m["event"].wait(0.5):
            if self._stop_event.is_set():
                self.resolve_modal("cancel")
                return "cancel"
        with self._cells_lock:
            self._modal = None
            return m.get("answer") or "cancel"

    # ---------- send-cards snapshot ----------
    def _avatar_prefetch(self, ordered_ids):
        '''Fetch the next chunk of avatar headshots in the background once the
        sender nears the end of what is already fetched (rolling window).'''

        def _work(chunk):
            try:
                urls = self.client.fetch_user_thumbnails(chunk)
            except Exception:
                return
            with self._cells_lock:
                self._avatars.update(urls)

        with self._cells_lock:
            chunk = ordered_ids[self._avatar_upto:self._avatar_upto + 100]
            self._avatar_upto += len(chunk)
        if chunk:
            threading.Thread(target=_work, args=(chunk,), daemon=True).start()

    def jobs_snapshot(self):
        with self._cells_lock:
            snap = {
                "run_id": self._status.get("started_at"),
                "phase": self._phase,
                "summary": self._summary,
                "preparation": dict(self._preparation),
                "sent": self._status.get("trades_sent", 0),
                "avatars": dict(self._avatars),
                "report": [dict(r) for r in self._report],
                "cells": [dict(c, trades=[dict(t) for t in c["trades"]])
                          for c in self._cells],
            }
            m = self._modal
            if m and not m.get("answer"):
                snap["modal"] = {"kind": m["kind"],
                                 "hold_wait_min": m["hold_wait_min"],
                                 "cap_wait_min": m["cap_wait_min"],
                                 "cap_fit": m.get("cap_fit"),
                                 "can_wait": m["can_wait"]}
            return snap

    def recipes_snapshot(self):
        with self._cells_lock:
            return {"run_id": self._status.get("started_at"),
                    "recipes": deepcopy(self._recipes)}

    def _set_phase(self, phase, summary=None):
        with self._cells_lock:
            self._phase = phase
            if summary is not None:
                self._summary = summary
        if phase == "done":
            self._build_report()

    def _set_preparation(self, stage, completed=0, total=0, item_id=None):
        with self._cells_lock:
            self._preparation = {"stage": stage, "completed": completed, "total": total,
                                 "item_id": str(item_id) if item_id is not None else None,
                                 "item_name": self._item_name(item_id) if item_id is not None else ""}
            if stage == "profiles":
                checked, delay = self._profiles.checked, self._profiles.waiting_seconds
                self._preparation.update(checked=checked, retry_in=delay)
                self._summary = f"{checked} checked" + (f" · resumes in {delay}s" if delay else "")

    # ---------- run report (feature 3) ----------
    def _build_report(self):
        agg, order = {}, []
        with self._cells_lock:
            for c in self._cells:
                for t in c["trades"]:
                    g = t["name"]
                    if g not in agg:
                        agg[g] = {"group": g, "sent": 0, "failed": 0, "skipped": 0}
                        order.append(g)
                    st = t["status"]
                    if st in ("sent", "dryrun"):
                        agg[g]["sent"] += 1
                    elif st == "failed":
                        agg[g]["failed"] += 1
                    elif st == "skipped":
                        agg[g]["skipped"] += 1
            self._report = [agg[g] for g in order]

    def _build_cells(self, global_user_priority, all_candidates):
        # priority comes back as an ordered [(user_id, data), ...] list
        cells, recipes = [], {}
        for user_id, u in global_user_priority:
            rows = []
            for tname in u["trade_types"]:
                td = all_candidates.get(tname, {}).get("trade_type", {})
                if tname not in recipes and td.get("preview"):
                    recipes[tname] = deepcopy(td["preview"])
                rows.append({"name": tname, "desc": td.get("description", ""),
                             "status": "queued", "detail": ""})
            cells.append({"user_id": str(user_id), "username": u["username"],
                          "oldest_days": u["oldest_days"], "trades": rows,
                          "state": "queued"})
        with self._cells_lock:
            self._cells = cells
            self._recipes = recipes

    def _planned_send_count(self):
        with self._cells_lock:
            if self.only_one_trade_per_tradegroup:
                return sum(len({parse_trade_group(t["name"])[0]
                                for t in c["trades"]}) for c in self._cells)
            return sum(len(c["trades"]) for c in self._cells)

    def _row(self, user_id, tname):
        with self._cells_lock:
            for c in self._cells:
                if c["user_id"] == str(user_id):
                    for t in c["trades"]:
                        if t["name"] == tname:
                            return t
        return None

    def _mark_remaining(self, state, detail):
        '''Give every still-queued cell a terminal look when the run stops early.'''
        with self._cells_lock:
            for c in self._cells:
                if c["state"] in ("queued", "active"):
                    c["state"] = state
                    for t in c["trades"]:
                        if t["status"] == "queued":
                            t["status"] = "dim"
                            t["detail"] = detail

    # ---------- logging helpers ----------
    def print(self, msg):
        self.log(msg)

    def _stoppable_sleep(self, sec):
        """Sleep in short slices so Stop reacts within ~0.5s instead of after
        the full configured delay."""
        end = time.time() + sec
        while time.time() < end and not self._stop_event.is_set():
            time.sleep(min(0.5, max(0.0, end - time.time())))

    # ---------- Auto startup delay (feature 2b) ----------
    SEND_SECONDS = 1.0     # ponytail: fixed per-POST estimate; the delays are pure sleeps
    ROBLOX_24H_CAP = 100   # fixed platform cap, not a setting
    HOLD_LIFETIME = 48 * 3600   # Roblox holds last exactly 2 days
    WARN_THRESHOLD_MIN = 480    # popup threshold: 8 hours

    def _start_delay_auto(self):
        return str(self.start_time_delay_minutes).strip().lower() == "auto"

    def _startup_seconds_left(self):
        minutes = self.start_time_delay_minutes
        if self._send_started_at is None or not isinstance(minutes, (int, float)):
            return 0.0
        return max(0.0, minutes * 60 - (time.monotonic() - self._send_started_at))

    @staticmethod
    def _fmt_duration(sec):
        sec = int(sec)
        if sec >= 3600:
            return f"{sec // 3600}h {(sec % 3600) // 60}m"
        return f"{sec // 60}m {sec % 60}s"

    def _sleep_with_progress(self, sec, label):
        end = time.monotonic() + sec
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0 or self._stop_event.is_set():
                return
            self._set_phase("waiting",
                            f"{label} - {self._fmt_duration(remaining)} remaining")
            self._stoppable_sleep(min(1.0, remaining))

    def _predict_hold_wait(self, offered_ids):
        """Auto mode hold wait, requirement-aware: an asset only blocks when
        its FREE (non-held) copies cannot cover the qty the largest single
        trade needs. Blocking assets wait for their furthest held copy
        (received+48h) plus a 5-minute grace.
        Returns wait seconds (0 = nothing blocking, None = unknown)."""
        try:
            rows = self.client.fetch_own_collectibles(self.your_user_id)
        except Exception as e:
            self.print(f"[hold-wait] collectibles fetch failed: {e}")
            return None
        if rows is None:
            # fetch signals "unknown" (mid-pagination failure) with None -
            # distinct from [] (genuinely nothing held). Never treat as 0.0 here.
            return None
        if rows and all("isOnHold" not in r for r in rows):
            self.print("[hold-wait] collectibles response lacks isOnHold - skipping hold wait")
            return None
        needed = {}
        for g in self.load_local_groups().values():
            for aid, info in g["offering_items"].items():
                try:
                    q = int(info.get("qty", 1))
                except (TypeError, ValueError):
                    q = 1
                needed[aid] = max(needed.get(aid, 0), q)
        now = time.time()
        totals, helds, asset_worst = {}, {}, {}
        for r in rows:
            try:
                asset_id = int(r.get("assetId"))
            except (TypeError, ValueError):
                continue
            if asset_id not in offered_ids:
                continue
            totals[asset_id] = totals.get(asset_id, 0) + 1
            if not r.get("isOnHold"):
                continue
            helds[asset_id] = helds.get(asset_id, 0) + 1
            clear_at = self._received_time(r) + self.HOLD_LIFETIME
            if clear_at > asset_worst.get(asset_id, 0.0):
                asset_worst[asset_id] = clear_at
        worst, blocking = None, 0
        for aid, held_count in helds.items():
            free = totals.get(aid, 0) - held_count
            if free >= needed.get(aid, 1):
                continue  # free copies already cover the largest single trade
            blocking += held_count
            if worst is None or asset_worst[aid] > worst:
                worst = asset_worst[aid]
        if not blocking:
            return 0.0
        wait = max(0.0, worst + 300.0 - now)
        self.print(f"[hold-wait] {blocking} blocking held cop"
                   f"{'y' if blocking == 1 else 'ies'} (free copies cover the rest) - "
                   f"waiting ~{self._fmt_duration(wait)} for the furthest hold")
        return wait

    @staticmethod
    def _received_time(entry):
        """'updated' field: ISO 8601 string or epoch seconds. Unknown -> now."""
        raw = entry.get("updated")
        if isinstance(raw, (int, float)):
            return float(raw)
        if isinstance(raw, str):
            try:
                return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
        return time.time()

    def _sync_hold_blacklist(self):
        """Ground truth at send start: rebuild the hold blacklist from one
        fresh tradableItems pass. Holds that cleared during startup waits
        unblock their copies; still-held stay excluded. Copies parked later
        by failed sends persist (this runs once, before the first send)."""
        fresh = set()
        try:
            for raw in self.client.iter_tradable_items(self.your_user_id):
                if raw.get("isOnHold") and raw.get("collectibleItemInstanceId"):
                    fresh.add(str(raw["collectibleItemInstanceId"]))
        except Exception as e:
            self.print(f"[hold-sync] re-check failed ({e}) - keeping current hold set")
            return
        self.ccid_on_hold_blacklist = fresh
        self.print(f"[hold-sync] {len(fresh)} copy(ies) on hold at send start")

    def _calc_cap_wait(self, planned, now):
        """Earliest-start seconds so no rolling 24h window exceeds Roblox's
        100-trade cap, from trade_log.json (pruned at read)."""
        if not planned or planned < 1:
            return 0.0
        times = sorted(e["time"] for e in state.load_trade_log())
        if planned > self.ROBLOX_24H_CAP:
            self.print(f"[cap] planned {planned} sends exceeds Roblox's 24h cap of "
                       f"{self.ROBLOX_24H_CAP} - the run will stop at the limit.")
            planned = self.ROBLOX_24H_CAP
        # schedule offsets from the built cells (user/type send order)
        offs, t, prev_cell = [], 0.0, None
        with self._cells_lock:
            for c in self._cells:
                for _ in c["trades"]:
                    if prev_cell is not None:
                        t += ((self.delay_between_users if prev_cell != c["user_id"]
                               else self.delay_between_trade_types) + self.SEND_SECONDS)
                    offs.append(t)
                    prev_cell = c["user_id"]
        offs = offs[:planned]
        times_desc = list(reversed(times))
        wait = 0.0
        for i, off in enumerate(offs):
            allowed = (self.ROBLOX_24H_CAP - 1) - i  # log entries allowed in window at send i
            if allowed < 0:
                break
            if allowed < len(times_desc):
                need = times_desc[allowed] + 1.0 + 86400.0 - (now + off)
                wait = max(wait, need)
        return max(0.0, wait)

    def _cap_fit(self, planned, deadline_wait):
        """Largest send count whose 24h-cap wait fits within deadline_wait
        (0 = start now) - lets the user trade fewer sends for an earlier
        start. Monotone in planned, so binary search: O(log n) calls."""
        lo, hi = 0, max(0, planned)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self._calc_cap_wait(mid, time.time()) <= deadline_wait:
                lo = mid
            else:
                hi = mid - 1
        return lo

    # ---------- 2a: park our copies named in failed trades ----------
    def park_copies(self, ccids, reason):
        """RobloxClient park_cb: park OUR copies from a failed trade.
        ON_HOLD -> session hold set (skipped by _pick_ccids); anything else
        invalid -> hard session exclusion too. Partner-side instances are
        never parked (they are not in our inventory)."""
        parked = []
        for ccid in ccids:
            if ccid not in self._own_ccids:
                continue
            if reason == "ON_HOLD":
                self.ccid_on_hold_blacklist.add(ccid)
            else:
                state.toggle_session_ccid("hard", ccid, True)
                self.ccid_on_hold_blacklist.add(ccid)
            parked.append(ccid)
        if parked:
            label = "on hold" if reason == "ON_HOLD" else "invalid"
            names = ", ".join(self._ccid_name(c) for c in parked)
            self.print(f"Parking copy(ies) of {names} for this session ({label})")

    def _ccid_name(self, ccid):
        asset_id = self._ccid_asset.get(ccid)
        return self._item_name(asset_id) if asset_id is not None else ccid

    # ---------- parity helpers restored from Main.py ----------
    _NAMES_CACHE_FILE = os.path.join("item caches", "item_names_cache.json")

    def _load_names_cache(self):
        try:
            with open(state.store_path(self._NAMES_CACHE_FILE), "r",
                      encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_names_cache(self):
        try:
            path = state.store_path(self._NAMES_CACHE_FILE)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.item_names_cache, f, indent=2)
        except OSError as e:
            self.print(f"Error saving item names cache: {e}")

    def _validate_opt_secret(self):
        """Parity of Main.validate_opt_secret: warn-only format check."""
        secret = (self.cfg.get("credentials", {}) or {}).get("opt_secret", "") or ""
        if secret and not re.fullmatch(r"[A-Z2-7]+=*", secret):
            self.print("Warning: opt_secret does not look like a valid base32 TOTP key; "
                       "2FA challenges may fail.")

    def _cleanup_old_cache_files(self):
        """Parity of Main.cleanup_old_cache_files: purge owner caches older than 1h."""
        cache_dir = state.store_path("item caches")
        cutoff = time.time() - 3600
        purged = 0
        try:
            for fn in os.listdir(cache_dir):
                if not fn.startswith("owners_cache_"):
                    continue
                p = os.path.join(cache_dir, fn)
                try:
                    if os.path.getmtime(p) < cutoff:
                        os.remove(p)
                        purged += 1
                except OSError:
                    pass
        except OSError:
            pass
        if purged:
            self.print(f"Cleaned up {purged} stale owner cache file(s).")

    def _notification_route(self):
        return discord_connect.resolve("trades", self.bot_token, self.bot_channel)

    def send_discord_webhook(self, content):
        try:
            token, channel = self._notification_route()
            if token and channel:
                from core import discord_bot
                discord_bot.post(token, channel, {"content": content})
        except Exception as e:
            self.print(f"Discord post failed: {e}")

    def _live_payload(self):
        fields = []
        if self._live_candidates:
            fields.append({"name": "Candidates",
                           "value": str(self._live_candidates), "inline": True})
        fields.append({"name": "Trades sent",
                       "value": str(self._status.get("trades_sent", 0)),
                       "inline": True})
        return {"embeds": [{"title": self._live_title,
                            "description": self._live_desc,
                            "color": self._live_color,
                            "fields": fields,
                            "footer": {"text": "Limdex Trades"}}]}

    def live_webhook(self, title=None, desc=None, color=None, force=False):
        """One Discord message that edits itself as the run progresses.
        Milestones rewrite the embed instead of stacking messages; non-forced
        calls are throttled so a send burst can't hit webhook rate limits."""
        if title is not None:
            self._live_title, self._live_desc, self._live_color = \
                title, desc or "", color
        if getattr(self, "_live_creation_uncertain", False):
            return
        now = time.time()
        if not force and now - self._live_last < 4:
            return
        # throttle failed attempts too, else a dead URL retried every send
        self._live_last = now
        try:
            token, channel = self._notification_route()
            if not (token and channel):
                return
            from core import discord_bot
            # A message can only be edited by its original destination.
            route = (hashlib.sha256(str(token).encode()).digest(), channel)
            if getattr(self, "_live_route", route) != route:
                self._live_msg_id = None
            self._live_route = route
            payload = self._live_payload()
            if self._live_msg_id is None:
                self._live_msg_id = discord_bot.create(token, channel, payload)
                if self._live_msg_id is None:
                    raise RuntimeError("Discord message create failed")
            else:
                ok, status = discord_bot.patch(token, channel, self._live_msg_id, payload)
                if status == 404:
                    self._live_msg_id = None
                elif not ok:
                    self.print(f"Discord patch failed: HTTP {status}")

        except Exception as e:
            if getattr(e, "outcome", None) == "unknown" and self._live_msg_id is None:
                self._live_creation_uncertain = True
            # message gone (deleted in Discord?) - recreate on next update
            if getattr(getattr(e, "response", None), "status_code", None) == 404:
                self._live_msg_id = None
            self.print(f"Discord message failed: {e}")

    # ---------- local groups -> trade types ----------
    def load_local_groups(self):
        groups = state.load_trade_groups()
        configs = {}
        for g in groups:
            if not isinstance(g, dict):
                self.print(f"Skipping malformed trade group (not an object): {g!r}")
                continue
            name = str(g.get("name", "")).strip()
            if not name:
                continue
            try:
                offering = {int(aid): {"qty": int(qty)}
                            for aid, qty in (g.get("offer") or {}).items()}
                required = {int(aid): int(qty)
                            for aid, qty in (g.get("require") or {}).items()}
                configs[name] = {
                    "offering_items": offering,
                    "required_items": required,
                    "offering_robux": int(g.get("offer_robux", 0) or 0),
                    "required_robux": int(g.get("require_robux", 0) or 0),
                }
            except (TypeError, ValueError) as e:
                # a bad row used to kill the whole run inside the unguarded
                # setup phase - skip it loudly instead
                self.print(f"Skipping malformed trade group '{name}': {e}")
        return configs

    @staticmethod
    def _trade_sig(config):
        """Content fingerprint of a trade group (name-independent): offer and
        require items+qty plus robux, first 10 hex chars of sha256. Identical
        content -> identical sig regardless of naming or item order."""
        canon = json.dumps({
            "o": sorted([str(a), int(i.get("qty", 1))]
                        for a, i in config["offering_items"].items()),
            "r": sorted([str(i), int(q)]
                        for i, q in config["required_items"].items()),
            "robux": [int(config.get("offering_robux", 0) or 0),
                      int(config.get("required_robux", 0) or 0)],
        }, sort_keys=True)
        return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:10]

    def generate_trade_types(self):
        """Parity of Main.generate_trade_types over local groups."""
        trade_types = []
        configs = self.load_local_groups()
        for config_name, config in configs.items():
            required_items = config["required_items"]
            offering_items_desc = []
            for asset_id, item_info in config["offering_items"].items():
                qty = item_info.get("qty", 1)
                name = item_info.get("name") or self._item_name(asset_id)
                offering_items_desc.append(f"{qty}x {name}" if qty > 1 else name)
            offer_robux = config.get("offering_robux", 0)
            if offer_robux:
                offering_items_desc.append(f"Robux {offer_robux}")
            offering_desc = " + ".join(offering_items_desc)
            required_items_desc = []
            for item_id, qty in required_items.items():
                item_name = self.item_names_cache.get(str(item_id)) or self._item_name(item_id)
                required_items_desc.append(
                    f"{qty}x {item_name}" if qty > 1 else item_name)
            req_robux = config.get("required_robux", 0)
            if req_robux:
                required_items_desc.append(f"Robux {req_robux}")
            required_desc = ", ".join(required_items_desc)
            context = self._pricing_context_by_group.get(config_name, {})
            preview_items = deepcopy(context.get("preview_items") or {})
            for item_id in (*config["offering_items"], *required_items):
                preview_items.setdefault(str(item_id), {"name": self._item_name(item_id)})
            trade_types.append({
                "type": config_name,
                "config_name": config_name,
                "required_items": required_items,
                "sig": self._trade_sig(config),
                "description": f"{offering_desc} for {required_desc}",
                "preview": {
                    "path": "custom", "group_name": config_name,
                    "payload": {
                        "offer": {str(a): i.get("qty", 1) for a, i in config["offering_items"].items()},
                        "require": {str(a): q for a, q in required_items.items()},
                        "offer_robux": offer_robux, "require_robux": req_robux,
                    },
                    "generation": deepcopy(context.get("generation") or {}),
                    "pricing": {key: deepcopy(context[key]) for key in (
                        "display_basis", "display_unit", "display_source", "offer_display_value",
                        "request_display_value", "offer_rap", "request_rap", "usd_available",
                        "offer_usd", "request_usd") if key in context} or None,
                    "reviewItems": preview_items,
                },
            })
        self.print(f"Generated {len(trade_types)} trade types:")
        for t in trade_types:
            self.print(f"  - {t['type']}: {t['description']}")
        return trade_types

    # ---------- own inventory ----------
    def fetch_own_inventory(self):
        """Build user_ccids {asset_id: [{ccid,...}]} + hold blacklist from tradableItems."""
        self.user_ccids = {}
        self.ccid_on_hold_blacklist = set()
        self._own_ccids = set()
        self._ccid_asset = {}
        for raw in self.client.iter_tradable_items(self.your_user_id):
            target = raw.get("itemTarget") or {}
            # Main.py parity: keys must be INT (groups use int asset ids).
            try:
                asset_id = int(target.get("targetId"))
            except (TypeError, ValueError):
                asset_id = None
            ccid = raw.get("collectibleItemInstanceId")
            if asset_id is None or not ccid:
                continue
            ccid = str(ccid)
            if raw.get("isOnHold"):
                self.ccid_on_hold_blacklist.add(ccid)
            self._own_ccids.add(ccid)
            self._ccid_asset[ccid] = asset_id
            self.user_ccids.setdefault(asset_id, []).append({"ccid": ccid})
        self.print(f"Fetched inventory: {sum(len(v) for v in self.user_ccids.values())} instances")

    def filter_blacklisted_ccids(self):
        """Session hard-blacklist (Blacklist page / send-strip X) + legacy Trade Bot
        blacklist file, removed from the offering pool entirely."""
        blacklisted = set(state.session_hard_ccids)
        legacy = state.store_path("blacklisted_ccids.json")
        try:
            if os.path.exists(legacy):
                with open(legacy, "r") as fh:
                    blacklisted |= set(str(c) for c in json.load(fh).get("blacklisted_ccids", []))
        except Exception as e:
            self.print(f"Warning: could not load legacy blacklist: {e}")
        if not blacklisted:
            self.print("No blacklisted CCIDs found")
            return
        removed = 0
        for asset_id, entries in self.user_ccids.items():
            kept = [e for e in entries if str(e.get("ccid")) not in blacklisted]
            removed += len(entries) - len(kept)
            self.user_ccids[asset_id] = kept
        self.print(f"Filtered out {removed} blacklisted/excluded CCID(s) total")

    def _pick_ccids(self, asset_id, qty):
        """Parity of Main._pick_ccids (rotation avoiding hold set)."""
        entries = self.user_ccids.get(asset_id, [])
        available = [e for e in entries if str(e.get("ccid")) not in self.ccid_on_hold_blacklist]
        if len(available) < qty:
            return None
        chosen = available[:qty]
        self.user_ccids[asset_id] = (
            available[qty:] + chosen +
            [e for e in entries if str(e.get("ccid")) in self.ccid_on_hold_blacklist]
        )
        return [str(e.get("ccid")) for e in chosen if e.get("ccid")]

    # ---------- owners chain (bc_copies_data, TTL caches) ----------
    def _item_name(self, item_id):
        entry = (getattr(self.client, 'rolimons_item_values', None) or {}).get(str(item_id))
        if isinstance(entry, (list, tuple)) and entry:
            return entry[0]
        return str(item_id)

    def _log_hit_once(self, item_id, owners_len, source, cache_time):
        """One line per item per run for cached owner loads (name + age)."""
        if item_id in self._owners_hit_logged:
            return
        self._owners_hit_logged.add(item_id)
        age = max(0, int(time.time() - cache_time)) // 60
        self.print(f"[owners] {self._item_name(item_id)} ({item_id}): "
                   f"{owners_len} owners ({source} cache, age {age}m)")

    def _cached_item_owners(self, item_id, *, quiet=False):
        """Only read existing owner rows. None is a miss, [] is a valid hit."""
        current_time = time.time()
        is_bundle = str(item_id) in {str(value) for value in getattr(self.client, "bundle_ids", set())}
        if item_id in self.owners_memory_cache:
            cache_time, owners, *kind = self.owners_memory_cache[item_id]
            if 0 <= current_time - cache_time < 3600 and (not is_bundle or kind == ["bundle"]):
                if not quiet:
                    self._log_hit_once(item_id, len(owners), "memory", cache_time)
                return owners
        cache_file = state.store_path(os.path.join("item caches", f"owners_cache_{item_id}.json"))
        try:
            with open(cache_file, "r") as fh:
                data = json.load(fh)
            if not isinstance(data, dict) or not isinstance(data.get("owners"), list):
                return None
            cache_time, owners, kind = data.get("timestamp", 0), data["owners"], data.get("item_kind")
            if 0 <= current_time - cache_time < 3600 and (not is_bundle or kind == "bundle"):
                self.owners_memory_cache[item_id] = (cache_time, owners, kind)
                if not quiet:
                    self._log_hit_once(item_id, len(owners), "disk", cache_time)
                return owners
        except (OSError, ValueError, TypeError, RecursionError):
            pass
        return None

    def _get_raw_item_owners(self, item_id):
        cached = self._cached_item_owners(item_id)
        if cached is not None:
            return cached
        current_time = time.time()
        self.print(f"[owners] {self._item_name(item_id)} ({item_id}): fetching fresh data...")
        try:
            owners = self._get_item_owners_api(item_id)
        except Exception as e:
            self.print(f"API fetch failed for item {item_id}: {e}")
            return []
        is_bundle = str(item_id) in {str(value) for value in getattr(self.client, "bundle_ids", set())}
        kind = "bundle" if is_bundle else "asset"
        self.owners_memory_cache[item_id] = (current_time, owners, kind)
        cache_file = state.store_path(os.path.join("item caches", f"owners_cache_{item_id}.json"))
        try:
            os.makedirs(os.path.dirname(cache_file), exist_ok=True)
            with open(cache_file, "w") as fh:
                json.dump({"timestamp": current_time, "owners": owners,
                           "item_kind": kind}, fh, indent=2)
        except Exception as e:
            self.print(f"Failed to save disk cache for item {item_id}: {e}")
        return owners

    def _get_item_owners_api(self, item_id):
        """Premium-only owners from bc_copies_data (parity of Main 697-752)."""
        self.print(f"Fetching owners for item {item_id} via Rolimons session...")
        bc = self.client.fetch_bc_copies_data(
            item_id,
            log_fn=self.print,
            should_abort=lambda: self._stop_event.is_set(),
            is_bundle=str(item_id) in {
                str(value) for value in getattr(self.client, "bundle_ids", set())
            },
        )
        if not bc:
            self.print(f"No BC copies data available for item {item_id}")
            return []
        current_time = time.time()
        owners = []
        num_bc_copies = int(bc.get("num_bc_copies", 0) or 0)
        for idx in range(num_bc_copies):
            owner_id = self.client._safe_get_indexed(bc.get("owner_ids", []), idx, None)
            if owner_id is None:
                continue
            owner_name = self.client._safe_get_indexed(bc.get("owner_names", []), idx, "")
            bc_uaid = self.client._safe_get_indexed(bc.get("bc_uaids", []), idx, "")
            bc_serial = self.client._safe_get_indexed(bc.get("bc_serials", []), idx, None)
            bc_updated = self.client._safe_get_indexed(bc.get("bc_updated", []), idx, 0)
            bc_last_online = self.client._safe_get_indexed(bc.get("bc_last_online", []), idx, 0)
            if not bc_updated:
                continue
            bc_updated_seconds = bc_updated / 1000 if bc_updated > 1e12 else bc_updated
            days_owned = (current_time - bc_updated_seconds) / 86400
            last_online_days = (current_time - bc_last_online) / 86400 if bc_last_online else 999
            owners.append({
                "user_id": owner_id,
                "username": owner_name,
                "days_owned": days_owned,
                "last_online_days": last_online_days,
                "serial": bc_serial if bc_serial else "N/A",
                "uaid": str(bc_uaid),
            })
        self.print(f"API returned {len(owners)} valid owners for item {item_id}")
        return owners

    def _owner_excluded(self, user_id):
        count = getattr(self, "_top_value_exclusion_count",
                        self.cfg.get("filters", {}).get("exclude_top_value_count", 0))
        return (not valid_count(count)
                or not getattr(self, "_recipient_exclusions_ready", count == 0)
                or str(user_id) in getattr(self, "_excluded_user_ids", ()))

    def _recipient_excluded(self, user_id):
        profiles = getattr(self, "_profiles", None)
        return (self._owner_excluded(user_id)
                or (profiles is not None and profiles.excluded(user_id)))

    def _load_recipient_exclusions(self, *, stop_check=None):
        self._excluded_user_ids = frozenset()
        self._recipient_exclusions_ready = False
        self._profiles = None
        filters = self.cfg.get("filters", {})
        self.owned_min_days = filters.get("owned_since_min_days", 2)
        self.owned_max_days = filters.get("owned_since_max_days", 900)
        self.last_online_days = filters.get("last_online_max_days", 140)
        count = filters.get("exclude_top_value_count", 0)
        self._top_value_exclusion_count = count
        stop_check = stop_check or self._stop_event.is_set
        try:
            if not valid_count(count):
                raise ValueError("Choose a supported recipient exclusion count")
            if stop_check():
                return False
            recipient_metrics.validate(filters)
            if recipient_metrics.enabled(filters):
                self._profiles = recipient_metrics.RecipientProfiles(filters, self._stop_event.is_set)
            if count:
                self._set_phase("setup", "Loading recipient exclusions…")
                self._set_preparation("exclusions")
                def exclusion_progress(page, total):
                    self._set_phase("setup", f"Refreshing exclusions {page}/{total}…")
                    self._set_preparation("exclusions", page, total)
                snapshot = TopValueExclusions().load(
                    count, stop_check=stop_check,
                    progress=exclusion_progress)
                ids = snapshot["ranked_user_ids"][:count]
                if len(ids) != count or len(set(ids)) != count:
                    raise ValueError("Incomplete recipient exclusion list")
                self._excluded_user_ids = frozenset(ids)
                self.print(f"Recipient exclusions ready: {count} entries"
                           + (" (cached)" if snapshot["from_cache"] else ""))
                if not snapshot["persisted"]:
                    self.print("Recipient list ready, but could not save it for later runs.")
            if stop_check():
                return False
            self._recipient_exclusions_ready = True
            return True
        except recipient_metrics.MetricsError as exc:
            self._status["last_error"] = str(exc)
            self.print(self._status["last_error"])
            return False
        except Exception:
            self._status["last_error"] = "Recipient list unavailable; try again before starting."
            self.print(self._status["last_error"])
            return False

    def _prepare_recipients_and_inventory(self, pricing=None):
        cancelled = threading.Event()
        stop_check = lambda: cancelled.is_set() or self._stop_event.is_set()
        def exclusions():
            ok = self._load_recipient_exclusions(stop_check=stop_check)
            if not ok:
                cancelled.set()
            return ok
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="recipient-setup") as pool:
            prices = pool.submit(pricing) if pricing else None
            future = pool.submit(exclusions)
            try:
                self.your_user_id = self.client.get_user_id()
                if not self.your_user_id or stop_check():
                    return False
                self._validate_opt_secret()
                self._cleanup_old_cache_files()
                self.sent_trades = state.load_sent_trades()
                self._target_inv_cache.clear()
                self._owners_hit_logged.clear()
                if stop_check():
                    return False
                self.fetch_own_inventory()
                self.filter_blacklisted_ccids()
                if prices:
                    prices.result()
                return future.result() and not stop_check()
            finally:
                cancelled.set()

    def get_item_owners(self, item_id, min_days=None, max_days=None, max_users=None, required_qty=1):
        if min_days is None:
            min_days = self.owned_min_days
        if max_days is None:
            max_days = self.owned_max_days
        all_owners = self._get_raw_item_owners(item_id)
        filtered_for_config = self._filter_owners(item_id, all_owners, min_days, max_days)
        return self._cap_owners(filtered_for_config, max_users, required_qty)

    def _filter_owners(self, item_id, all_owners, min_days, max_days):
        # A warm result is reusable only for this exact, still-fresh owner
        # list and these exclusions. Profile decisions are always run-scoped.
        bounds = (min_days, max_days, self.last_online_days, self._excluded_user_ids,
                  self._top_value_exclusion_count, self._recipient_exclusions_ready)
        cached = self._warm_owners.get(item_id)
        if cached and cached[0] is all_owners and cached[1] == bounds:
            return cached[2]
        rows = [
            o for o in all_owners
            if o["last_online_days"] <= self.last_online_days
            and (min_days <= o["days_owned"] < max_days)
            and not self._owner_excluded(o["user_id"])
        ]
        self._warm_owners[item_id] = (all_owners, bounds, rows)
        return rows

    @staticmethod
    def _cap_owners(owners, max_users, required_qty):
        if max_users is not None:
            user_items = defaultdict(list)
            eligible_users = set()
            filtered_owners = []
            for o in owners:
                filtered_owners.append(o)
                user_items[o["user_id"]].append(o["uaid"])
                if len(user_items[o["user_id"]]) >= required_qty:
                    eligible_users.add(o["user_id"])
                    if len(eligible_users) >= max_users:
                        break
            owners = filtered_owners
        return owners

    # ---------- candidates ----------
    def cached_preview(self, groups, filters):
        """Warm owner filters without reserving a worker or authorizing recipients."""
        excluded = TopValueExclusions().cached_ids(filters.get("exclude_top_value_count", 0))
        if excluded is None:
            return []
        # Keep the preview's profile decisions, cancellation and ranked list
        # separate. Only immutable owner inputs can be shared with a real run.
        local = TradeBotService(None, {"filters": filters, "delays": {}, "trading_limits": {}},
                                log_fn=lambda _: None)
        local._excluded_user_ids = frozenset(excluded)
        local._recipient_exclusions_ready = True
        local._warm_owners = self._warm_owners.copy()
        if recipient_metrics.enabled(filters):
            local._profiles = recipient_metrics.RecipientProfiles(
                filters, lambda: self._status["running"], cache_only=True)
        gathered, results = {}, {}
        for group in groups:
            if self._status["running"]:
                return []
            required = {int(k): int(v) for k, v in group["require"].items()}
            sig = tuple(required.items())
            if sig not in results:
                for asset in required:
                    if asset in gathered:
                        continue
                    raw = self._cached_item_owners(asset, quiet=True)
                    gathered[asset] = (local._filter_owners(asset, raw, local.owned_min_days,
                                                            local.owned_max_days) if raw else [])
                results[sig] = local.find_candidates_for_trade_type({"required_items": required}, gathered)
            for uid, info in results[sig].items():
                local._record_match(uid, info, [group["name"]])
        if not self._status["running"]:
            self._warm_owners = {i: local._warm_owners[i] for i in gathered if i in local._warm_owners}
        return list(local._partial_users.values())

    def _record_match(self, uid, info, names):
        if not info["username"] or self._stop_event.is_set():
            return
        with self._cells_lock:
            row = self._partial_users.setdefault(uid, {
                "user_id": uid, "username": info["username"],
                "oldest_days": info["days_owned"], "trade_types": []})
            row["oldest_days"] = max(row["oldest_days"], info["days_owned"])
            row["trade_types"].extend(names)
            self._preview_revision += 1

    def preview_snapshot(self):
        with self._cells_lock:
            final = getattr(self, "last_user_priority", None)
            if final is not None:
                return final, False
            if self._stop_event.is_set() or not self._partial_users:
                return None, False
            return [dict(row, trade_types=row["trade_types"][:])
                    for row in self._partial_users.values()], True

    def invalidate_idle_preview(self):
        """An old run's results cannot describe a newly edited queue."""
        with self._cells_lock:
            if not self._status["running"] and self.last_user_priority is not None:
                self.last_user_priority = None
                self._preview_revision += 1

    def find_candidates_for_trade_type(self, trade_type, gathered=None, names=()):
        profiles = getattr(self, "_profiles", None) if gathered is not None else None
        if profiles:
            self._profiles.check_running()
        required_items = trade_type["required_items"]
        candidates_set = None
        all_filtered_users = {}
        single_item = len(required_items) == 1 and list(required_items.values())[0] == 1
        for asset_id, qty in required_items.items():
            if gathered is None:
                owners = self.get_item_owners(asset_id, required_qty=qty,
                                              max_users=100 if single_item else None)
            else:
                owners = gathered[asset_id]
                if single_item and profiles:
                    # Only ask about enough owners to fill the existing 100-user cap.
                    first = {}
                    def ids():
                        for owner in owners:
                            first.setdefault(str(owner["user_id"]), owner)
                            yield owner["user_id"]
                    def publish(uid):
                        self._record_match(first[uid]["user_id"], first[uid], names)
                    allowed = profiles.select(ids(), limit=100, on_match=publish if names else None)
                    owners = self._cap_owners(
                        (o for o in owners if str(o["user_id"]) in allowed), 100, qty)
                elif single_item:
                    owners = self._cap_owners(owners, 100, qty)
            user_groups = defaultdict(list)
            for o in owners:
                user_groups[o["user_id"]].append({
                    "days": o["days_owned"],
                    "username": o["username"],
                    "uaid": o["uaid"],
                })
            filtered_users = {}
            for u, g in user_groups.items():
                if len(g) >= qty and all(
                        self.owned_min_days <= item["days"] < self.owned_max_days for item in g):
                    sorted_items = sorted(g, key=lambda x: x["days"], reverse=True)
                    filtered_users[u] = {
                        "username": g[0]["username"],
                        "uaids": [item["uaid"] for item in sorted_items[:qty]],
                        "days_owned": sorted_items[0]["days"],
                    }
            all_filtered_users[asset_id] = filtered_users
            user_set = set(filtered_users.keys())
            candidates_set = user_set if candidates_set is None else candidates_set & user_set
        final_candidates = {}
        for user_id in candidates_set or set():
            username = None
            all_uaids = []
            max_days_owned = 0
            for asset_id in required_items.keys():
                if user_id in all_filtered_users[asset_id]:
                    user_data = all_filtered_users[asset_id][user_id]
                    if username is None:
                        username = user_data["username"]
                    all_uaids.extend(user_data["uaids"])
                    if user_data["days_owned"] > max_days_owned:
                        max_days_owned = user_data["days_owned"]
            if username:
                final_candidates[user_id] = {
                    "username": username,
                    "uaids": all_uaids,
                    "days_owned": max_days_owned,
                }
        if profiles and not single_item and final_candidates:
            # Check quantities, common ownership and usable names before any I/O.
            keys = {str(uid): uid for uid in final_candidates}
            def publish_group(uid):
                self._record_match(keys[uid], final_candidates[keys[uid]], names)
            allowed = profiles.select(final_candidates, on_match=publish_group if names else None)
            return {uid: row for uid, row in final_candidates.items() if str(uid) in allowed}
        if names and not profiles:
            for uid, info in final_candidates.items():
                self._record_match(uid, info, names)
        return final_candidates

    def find_candidates(self, trade_types):
        profiles = getattr(self, "_profiles", None)
        if profiles is None:
            return self._find_candidates(trade_types)
        # Small intersections can share the player pool while we gather more
        # items. No player lookups survive into review or sending.
        with profiles, ThreadPoolExecutor(max_workers=recipient_metrics.WORKERS,
                                          thread_name_prefix="matching") as pool:
            result = self._find_candidates(trade_types, pool)
        self.print(f"[recipients] {profiles.checked} checked, {profiles.fetched} fetched, "
                   f"{profiles.cached} cached.")
        if not profiles.saved:
            self.print("[recipients] Could not save the local profile cache.")
        return result

    def _find_candidates(self, trade_types, pool=None):
        self._set_phase("searching")
        # Phase 1: warm every unique required item's owner cache exactly once.
        unique_ids = []
        seen = set()
        for tt in trade_types:
            for asset_id in tt["required_items"].keys():
                if asset_id not in seen:
                    seen.add(asset_id)
                    unique_ids.append(asset_id)
        total = len(unique_ids)
        gathered, jobs = {}, {}
        ready, aliases = defaultdict(dict), defaultdict(list)
        order = {asset_id: i for i, asset_id in enumerate(unique_ids)}
        for tt in trade_types:
            required = tt["required_items"]
            if required:
                signature = tuple(required.items())
                last = max(required, key=order.get)
                ready[last][signature] = tt
                if getattr(self, "_status", {}).get("running"):
                    aliases[signature].append(tt["type"])
        self.print(f"[owners] Gathering owners for {total} unique item(s) "
                   f"across {len(trade_types)} trade group(s)...")
        stopped = False
        for i, asset_id in enumerate(unique_ids, 1):
            if pool:
                self._profiles.check_running()
            self._set_preparation("owners", i - 1, total, asset_id)
            self._set_phase("searching",
                            f"Gathering owners {i}/{total} items "
                            f"({self._item_name(asset_id)})")
            if self._stop_event.is_set():
                self.print("Stop requested - halting candidate search.")
                stopped = True
                break
            try:
                owners = self.get_item_owners(asset_id)
            except Exception as e:
                self.print(f"[owners] {self._item_name(asset_id)} "
                           f"({asset_id}): fetch failed ({e})")
                owners = []
            gathered[asset_id] = owners
            for signature, tt in ready[asset_id].items():
                # Publish each group as soon as its last required item arrives.
                rows = {aid: gathered[aid] for aid in tt["required_items"]}
                args = (tt, rows, aliases[signature])
                jobs[signature] = (pool.submit(self.find_candidates_for_trade_type, *args)
                                   if pool else self.find_candidates_for_trade_type(*args))
            self._set_preparation("owners", i, total, asset_id)
        if not stopped:
            self._set_phase("searching", "Matching combinations...")
            self.print("[owners] Owner gathering complete - matching combinations...")

        # Preserve queue order even if the later groups finished first.
        all_candidates = {}
        eligible = 0
        for index, trade_type in enumerate(trade_types):
            self._set_preparation("matching", index, len(trade_types))
            job = jobs.get(tuple(trade_type["required_items"].items()))
            if pool:
                self._profiles.check_running()
                if job is None:
                    cands = {}
                else:
                    while not wait([job], timeout=0.1).done:
                        self._set_preparation("profiles", index, len(trade_types))
                    cands = job.result()
            else:
                cands = job or {}
            all_candidates[trade_type["type"]] = {
                "trade_type": trade_type,
                "candidates": cands,
            }
            if cands:
                eligible += 1
            self._set_preparation("matching", index + 1, len(trade_types))
        self.print(f"[owners] Matching complete: {eligible}/{len(trade_types)} "
                   f"trade group(s) have eligible candidates.")
        return all_candidates

    def get_global_user_priority(self, all_candidates):
        """Verbatim adaptation of Main 954-1046."""
        user_priorities = {}
        for trade_type_name, trade_data in all_candidates.items():
            for user_id, info in trade_data["candidates"].items():
                if user_id not in user_priorities:
                    user_priorities[user_id] = {
                        "username": info["username"],
                        "oldest_days": info["days_owned"],
                        "trade_types": [],
                        "all_trade_types": [],
                    }
                if info["days_owned"] > user_priorities[user_id]["oldest_days"]:
                    user_priorities[user_id]["oldest_days"] = info["days_owned"]
                user_priorities[user_id]["trade_types"].append(trade_type_name)
                user_priorities[user_id]["all_trade_types"].append(trade_type_name)

        filtered_user_priorities = {}
        for user_id, user_data in user_priorities.items():
            available_trade_types = list(user_data["all_trade_types"])
            if self.only_one_trade_per_tradegroup:
                available_trade_types.sort(
                    key=lambda name: parse_trade_group(name)[1])
            if available_trade_types:
                filtered_user_priorities[user_id] = {
                    "username": user_data["username"],
                    "oldest_days": user_data["oldest_days"],
                    "trade_types": available_trade_types,
                    "all_trade_types": user_data["all_trade_types"],
                }
        sorted_users = sorted(filtered_user_priorities.items(),
                              key=lambda x: x[1]["oldest_days"], reverse=False)
        self.print("\nGlobal user priority list (sorted by oldest owned item - youngest oldest first):")
        for i, (user_id, data) in enumerate(sorted_users[:10], 1):
            preview = data.get("all_trade_types", data["trade_types"])
            self.print(f"  {i}. {data['username']} - {data['oldest_days']:.1f} days - "
                       f"Trade types: {', '.join(preview)}")
        self._write_users_txt(sorted_users)
        final = [
            {"user_id": uid, "username": d["username"],
             "oldest_days": d["oldest_days"], "trade_types": d["trade_types"]}
            for uid, d in sorted_users]
        with self._cells_lock:
            self.last_user_priority = final
            self._partial_users.clear()
            self._preview_revision += 1
        return sorted_users

    def _write_users_txt(self, sorted_users,
                         header="Global user priority list (sorted by oldest owned item - youngest oldest first)"):
        try:
            path = state.store_path("users.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"{header}:\n")
                for i, (user_id, data) in enumerate(sorted_users[:100], 1):
                    all_types = data.get("all_trade_types", data["trade_types"])
                    f.write(f"  {i}. {data['username']} - {data['oldest_days']:.1f} days - "
                            f"Trade types: {', '.join(all_types)}\n")
            self.print(f"Top {min(100, len(sorted_users))} users saved to users.txt")
        except Exception as e:
            self.print(f"Error saving users.txt: {e}")

    # ---------- sending ----------
    def _target_inventory(self, user_id):
        """UAID->CCID source rows for a target, cached per run: users with
        several trade types would otherwise be re-fetched (paginated) per type."""
        cached = self._target_inv_cache.get(user_id)
        if cached is None:
            fetched = self.client.fetch_cloud_v2_inventory(user_id)
            if fetched is None:
                # fetch signals "unknown" (transient 429/mid-pagination
                # failure). Never cache the failure: an empty cache entry
                # would skip every trade to this user for the whole run.
                self.print(f"[send] target inventory UNKNOWN for user {user_id} "
                           f"- skipping their trades this pass (fetch failed, not empty)")
                return None
            cached = fetched
            self._target_inv_cache[user_id] = cached
        return cached

    def _describe_trade(self, offering_items, required_items, direction='down'):
        """One-line ASCII summary of the give/get sides with values for the log.
        Overpay convention: upgrade -> (give-get)/get (bot pays extra to reach the
        target); downgrade/custom -> (get-give)/give (bot receives extra)."""
        def side(items):
            parts, total, known = [], 0, True
            values = getattr(self.client, 'rolimons_item_values', None) or {}
            for asset_id, info in items.items():
                qty = info.get("qty", 1) if isinstance(info, dict) else int(info)
                entry = values.get(str(asset_id))
                val = None
                if isinstance(entry, (list, tuple)) and len(entry) > 3:
                    raw = entry[3] if entry[3] != -1 else entry[2]
                    if isinstance(raw, (int, float)) and raw >= 0:
                        val = int(raw)
                name = self._item_name(asset_id)
                if val is None:
                    known = False
                    parts.append(f"{name} x{qty}")
                else:
                    total += val * qty
                    disp = f"{val // 1000}k" if val >= 1000 else str(val)
                    parts.append(f"{name} x{qty} [{disp}]")
            return ", ".join(parts), total, known

        give_s, give_t, give_k = side(offering_items)
        get_s, get_t, get_k = side(required_items)
        out = f"give {give_s}; get {get_s}"
        if give_k and get_k and give_t > 0 and get_t > 0:
            if direction == 'up':
                pct = (give_t - get_t) / get_t * 100.0
            else:
                pct = (get_t - give_t) / give_t * 100.0
            out += f" ({'+' if pct >= 0 else ''}{pct:.1f}% overpay)"
        return out

    def _post_trade_card(self, target_user_id, target_username, offering_items,
                         offer_robux, required_items, req_robux, *, pricing=None):
        """Send the rendered trade card to the selected Discord channel."""
        try:
            token, channel = self._notification_route()
            if not (token and channel):
                return
            from core import discord_bot, trade_card
            from core.item_badges import badges_for
            values = getattr(self.client, "rolimons_item_values", None) or {}
            badge_map = (pricing or {}).get("item_badges")
            def _mk(items):
                out = []
                for asset_id, info in items.items():
                    qty = info.get("qty", 1) if isinstance(info, dict) else int(info)
                    e = values.get(str(asset_id)) or []
                    rap = e[2] if len(e) > 2 and isinstance(e[2], (int, float)) else 0
                    v = (e[3] if len(e) > 3
                         and isinstance(e[3], (int, float))
                         and e[3] > 0 else rap)
                    key = str(asset_id)
                    badges = (list(badge_map[key]) if isinstance(badge_map, dict)
                              and key in badge_map else list(badges_for(e, None)))
                    for _ in range(int(qty)):
                        out.append({"id": int(asset_id),
                                    "name": self._item_name(asset_id),
                                     "value": v, "rap": rap, "is_tag": False,
                                    "is_bundle": str(asset_id) in (getattr(self.client, 'bundle_ids', ()) or ()),
                                     "badges": list(badges),
                                     "is_projected": "projected" in badges})
                return out
            off = _mk(offering_items)
            req = _mk(required_items)
            pseudo = {"player_name": target_username,
                      "player_id": target_user_id,
                      "offer_items": off, "request_items": req,
                      "offer_value": sum(i["value"] for i in off),
                      "offer_rap": sum(i["rap"] for i in off),
                      "offer_robux": offer_robux or 0,
                      "request_value": sum(i["value"] for i in req),
                      "request_rap": sum(i["rap"] for i in req),
                      "request_robux": req_robux or 0}
            if pricing:
                pseudo["pricing"] = deepcopy(pricing)
            png = trade_card.render_trade_card(pseudo)
            if not png:
                self.print("trade card post failed: render produced no image")
                return
            inner = [{"type": 12, "items":
                      [{"media": {"url": "attachment://trade.png"}}]}]
            files = {"files[0]": ("trade.png", png, "image/png")}
            inner.append({"type": 1, "components": [
                {"type": 2, "style": 5, "label": "Rolimons Profile",
                 "url": f"https://www.rolimons.com/player/{target_user_id}"},
                {"type": 2, "style": 5, "label": "Send Trade",
                 "url": f"https://www.roblox.com/users/{target_user_id}/trade"}]})
            payload = {"flags": 32768,
                       "allowed_mentions": {"parse": []},
                       "components": [{"type": 17, "accent_color": 0x2ECC71,
                                       "components": inner}]}
            if self._stop_event.is_set():
                return
            ok, status, wait = discord_bot.post(token, channel, payload, files)
            if status == 429 and rate.number(wait) is not None:
                self.print(f"Trade card notification cooling down for {wait:.1f}s")
                self._stoppable_sleep(max(0.25, wait))
                if self._stop_event.is_set():
                    return
                ok, status, _ = discord_bot.post(token, channel, payload, files)
            if not ok:
                self.print(f"trade card post failed: HTTP {status}")
        except Exception as e:
            self.print(f"trade card post failed: {e}")

    def set_pricing_context(self, context_by_group_name):
        """Freeze non-execution valuation metadata for this sender run."""
        self._pricing_context_by_group = deepcopy(context_by_group_name or {})

    def send_trade(self, target_user_id, target_username, target_uaids, trade_type,
                    trade_types, dry_run=False, status_cb=None):
        if self._recipient_excluded(target_user_id):
            if status_cb:
                status_cb("skipped", "recipient excluded by filters")
            return False
        trade_type_info = next((t for t in trade_types if t["type"] == trade_type), None)
        if not trade_type_info:
            self.print(f"Trade type {trade_type} not found")
            if status_cb: status_cb("failed", "trade type not found")
            return False
        sig = trade_type_info.get("sig")
        user_id_str = str(target_user_id)

        def history_blocked():
            prior = self.sent_trades.get(user_id_str, [])
            views = [state.history_view(entry) for entry in prior]
            if any(view["is_excluded"] for view in views):
                self.print(f"Recipient {target_username} excluded by trade history")
                if status_cb:
                    status_cb("skipped", "recipient excluded by history")
                return True
            if self.only_one_trade_per_tradegroup:
                current_group, _ = parse_trade_group(trade_type)
                for view in views:
                    if view["group"] == current_group:
                        self.print(f"Already sent a trade in group {current_group} to {target_username}")
                        if status_cb:
                            status_cb("skipped", f"already sent a trade in group {current_group}")
                        return True
            if any(state.history_matches(view, trade_type, sig) for view in views):
                self.print(f"Already sent or skipped trade {trade_type} to {target_username}")
                if status_cb:
                    status_cb("skipped", "already sent or skipped earlier")
                return True
            return False

        config = self.load_local_groups()[trade_type_info["config_name"]]
        offering_items = config["offering_items"]
        offer_robux = config.get("offering_robux", 0)
        req_robux = config.get("required_robux", 0)

        if dry_run:
            if history_blocked():
                return False
            self.print(f"[DRY RUN] would send {trade_type} to {target_username} "
                       f"(uaids {target_uaids})")
            return True

        target_inv = self._target_inventory(target_user_id)
        if target_inv is None:
            if status_cb: status_cb("skipped", "target inventory unknown (fetch failed)")
            return False
        target_uaid_to_ccid = {}
        for item in target_inv:
            if item.get("uaid") and item.get("ccid"):
                target_uaid_to_ccid[str(item["uaid"])] = str(item["ccid"])
        target_ccids = []
        for uaid in target_uaids:
            ccid = target_uaid_to_ccid.get(str(uaid))
            if not ccid:
                self.print(f"Could not find CCID for target UAID {uaid} — skipping trade")
                if status_cb: status_cb("skipped", "no CCID for target UAID")
                return False
            target_ccids.append(ccid)

        # history entry: {f: fingerprint, g: group label, k: sent/skipped, t: ts}
        hist_entry = {"f": sig, "g": parse_trade_group(trade_type)[0],
                      "t": time.time()}

        def record_sent(u, t):
            self.sent_trades.setdefault(str(u), []).append({**hist_entry, "k": "sent"})
            state.save_sent_trades(self.sent_trades)
            # 24h-cap log: every successful send, written immediately
            # (dry-runs never reach this; NOT sent_trades.json)
            state.append_trade_log({"time": time.time(), "user": str(u),
                                    "group": parse_trade_group(t)[0]})

        def record_skipped(u, t):
            self.sent_trades.setdefault(str(u), []).append({**hist_entry, "k": "skipped"})
            state.save_sent_trades(self.sent_trades)

        self.print(f"[send] {trade_type} -> {target_username}: "
                   f"{self._describe_trade(offering_items, trade_type_info['required_items'], 'up' if str(trade_type).startswith('Up') else 'down')}")
        try:
            while True:
                if self._stop_event.is_set():
                    if status_cb:
                        status_cb("skipped", "stopped")
                    return False
                if history_blocked():
                    return False

                offer_ccids = []
                ccid_labels = {cc_: f"uaid {ua_} (from {target_username})"
                               for ua_, cc_ in zip(target_uaids, target_ccids)}
                for asset_id, item_info in offering_items.items():
                    required_qty = item_info.get("qty", 0)
                    picked = self._pick_ccids(asset_id, required_qty)
                    if picked is None:
                        name = item_info.get("name", str(asset_id))
                        self.print(f"Insufficient available CCIDs for {name} (need {required_qty})")
                        if status_cb: status_cb("skipped", f"insufficient copies of {name}")
                        return False
                    offer_ccids.extend(picked)
                    for ccid in picked:
                        ccid_labels[ccid] = f"{self._item_name(asset_id)} (your offer)"
                if not offer_ccids:
                    self.print("No CCIDs for your items.")
                    if status_cb: status_cb("skipped", "no CCIDs for your items")
                    return False

                payload = {
                    "senderOffer": {
                        "userId": self.your_user_id,
                        "collectibleItemInstanceIds": offer_ccids,
                        "robux": offer_robux,
                    },
                    "recipientOffer": {
                        "userId": target_user_id,
                        "collectibleItemInstanceIds": target_ccids,
                        "robux": req_robux,
                    },
                }
                prior_len = len(self.sent_trades.get(user_id_str, []))
                parked_before = set(self.ccid_on_hold_blacklist)
                if self._recipient_excluded(target_user_id):
                    return False
                result = self.client.execute_trade_send(
                    payload, target_username, user_id_str, trade_type,
                    record_sent=record_sent, record_skipped=record_skipped,
                    ccid_labels=ccid_labels)
                if result is True:
                    self._post_trade_card(
                        target_user_id, target_username, offering_items,
                        offer_robux, trade_type_info["required_items"], req_robux,
                        pricing=self._pricing_context_by_group.get(trade_type))
                    return True

                history = self.sent_trades.get(user_id_str, [])
                newly_parked_offered = (
                    (self.ccid_on_hold_blacklist - parked_before) & set(offer_ccids))
                if (result is False and newly_parked_offered
                        and len(history) == prior_len):
                    if status_cb:
                        status_cb("retry", "offered copy unavailable; trying another eligible copy")
                    continue

                if status_cb:
                    was_skipped = any(
                        state.history_view(entry)["is_skipped"]
                        and state.history_matches(state.history_view(entry), trade_type, sig)
                        for entry in history)
                    if len(history) > prior_len and was_skipped:
                        status_cb("skipped", "recipient privacy or on-hold item")
                    else:
                        status_cb("failed", "trade rejected (see log)")
                return result
        except Exception as e:
            self.print(f"Trade {trade_type} exception for {target_username}: {e}")
            for ln in traceback.format_exc().rstrip().splitlines():
                self.print(ln)
            if status_cb: status_cb("failed", f"exception: {e}")
            return False

    # ---------- run loop (parity of Main.run minus sharking/sheets) ----------
    def run(self, max_trades_sent=None, dry_run=False, *, setup_ready=False):
        if not self._status.get("running") and not self._review_required:
            self._send_started_at = time.monotonic()
        self.print("Starting trading bot...")
        # settings may have changed since __init__ - refresh the snapshots so
        # edits in the UI apply to the next run without restarting the app
        tl = self.cfg["trading_limits"]
        self.only_one_trade_per_tradegroup = bool(tl.get("only_one_trade_per_tradegroup", True))
        self.default_max_trades = tl.get("max_trades_sent")
        self.max_trades_from_file = bool(tl.get("max_trades_from_file", False))
        d = self.cfg["delays"]
        self.start_time_delay_minutes = d.get("start_time_delay_minutes", 0)
        self.delay_between_trade_types = d.get("between_trade_types_seconds", 1)
        self.delay_between_users = d.get("between_users_seconds", 5)
        self.disable_startup_warnings = bool(d.get("disable_startup_warnings", False))
        explicit_cap = max_trades_sent is not None
        if max_trades_sent is None:
            # fall back to the configured cap (UI may not pass one explicitly)
            max_trades_sent = self.default_max_trades

        def cap():
            """Live cap for this run: an explicit per-run override wins the
            whole run; otherwise re-read the config so the warning popup's
            'send up to N' button (which rewrites the config) applies live."""
            if explicit_cap:
                return max_trades_sent
            return self.cfg["trading_limits"].get("max_trades_sent")
        with self._cells_lock:
            self._cells = []
            self._recipes = {}
            self._avatars = {}
            self._avatar_upto = 0
            self._summary = ""
            self._report = []
        self._set_phase("setup")
        self._set_preparation("setup")
        # session exclusions (gate X-choices, hold re-includes) carry over
        # between runs; fetch_own_inventory re-observes holds fresh below
        # fresh run = a fresh live message (the old one stays as history)
        self._live_msg_id = None
        self._live_creation_uncertain = False
        self._live_last = 0.0
        if not setup_ready and not self._prepare_recipients_and_inventory():
            self._set_phase("done", self._status.get("last_error") or "Setup stopped or incomplete")
            return
        if not self._review_required:
            self.live_webhook("Limdex Trades started", "Initializing run…",
                             0x3498DB, force=True)

        # resolve item names for every required asset id (parity of auto_fetch_item_names)
        required_ids = set()
        for t in self.load_local_groups().values():
            required_ids.update(t["required_items"].keys())
        if required_ids:
            missing = [i for i in required_ids if str(i) not in self.item_names_cache]
            if missing:
                try:
                    self.item_names_cache = self.client.resolve_item_names(
                        sorted(required_ids), self.item_names_cache)
                    self._save_names_cache()
                except Exception as e:
                    self.print(f"Item name resolution failed: {e}")

        trade_types = self.generate_trade_types()
        if not trade_types:
            self.print("No trade groups configured. Add trades in the wizard first.")
            self._set_phase("done", "No trade groups configured")
            return

        trade_groups = set(parse_trade_group(t["type"])[0] for t in trade_types)
        self.print(f"Found {len(trade_groups)} unique trade group(s): {', '.join(sorted(trade_groups))}")
        # fingerprint prune: drop entries whose sig no longer matches a current
        # group (edited or deleted); legacy string entries prune by group name
        sigs = set(t["sig"] for t in trade_types)
        def prune_history():
            pruned = 0
            for uid in list(self.sent_trades):
                kept = [entry for entry in self.sent_trades[uid]
                        if ((view := state.history_view(entry))["kind"] == "structured"
                            and view["fingerprint"] in sigs)
                        or (view["kind"] != "structured" and view["group"] in trade_groups)]
                pruned += len(self.sent_trades[uid]) - len(kept)
                if kept:
                    self.sent_trades[uid] = kept
                else:
                    del self.sent_trades[uid]
            return pruned
        pruned = prune_history()
        if pruned:
            if not self._review_required:
                state.save_sent_trades(self.sent_trades)
            self.print(f"Ignoring {pruned} history entries for edited/deleted groups"
                       + (" until Start" if self._review_required else " (pruned)"))

        # The hold estimate uses our own collectibles, independent of matching.
        # Record its completion time so matching and review count toward the wait.
        auto = self._start_delay_auto() and not dry_run
        offered_ids = {aid for g in self.load_local_groups().values() for aid in g["offering_items"]}
        def estimate():
            return self._predict_hold_wait(offered_ids), time.monotonic()
        try:
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="hold-check") as pool:
                hold = pool.submit(estimate) if auto and offered_ids else None
                all_candidates = self.find_candidates(trade_types)
                if self._stop_event.is_set():
                    self._set_phase("done", "Stopped")
                    return
                global_user_priority = self.get_global_user_priority(all_candidates)
                hold_wait, hold_estimated_at = hold.result() if hold else (0.0, time.monotonic())
        except recipient_metrics.MetricsError as exc:
            self._recipient_exclusions_ready = False
            if self._stop_event.is_set():
                self._set_phase("done", "Stopped")
            else:
                self._status["last_error"] = str(exc)
                self.print(str(exc))
                self._set_phase("done", str(exc))
            return
        if hold_wait is None:
            # Hold state UNKNOWN (fetch failed mid-pagination): proceeding may
            # burn the 24h budget on held-copy rejections, but refusing to run
            # on any fetch blip breaks unattended auto mode - log it loudly.
            self.print("[hold-wait] UNKNOWN - collectibles fetch failed; "
                       "proceeding without hold wait (held copies may fail)")
            hold_wait = 0.0
        total_trades = sum(len(v) for v in self.sent_trades.values())
        hist_sent, hist_skipped = self._history_counts()
        self.print(f"History ledger: {hist_sent} sent + {hist_skipped} skipped = "
                   f"{total_trades} retained rows across {len(self.sent_trades)} users")
        self.print(f"Ledger scope: data root {state.data_dir()}, account "
                   f"{self.your_user_id}; local counts exclude unknown outcomes, "
                   f"sends from other data roots, and manual sends")
        sent_base = hist_sent if self.max_trades_from_file else 0
        if self.max_trades_from_file:
            self.print(f"File-based cap enabled: {hist_sent} successful historical "
                       f"sends count toward the limit; {hist_skipped} skipped rows do not")
        self.print(f"Max trades limit: {cap()}")
        self.print(f"Known 24h sends in this data root: "
                   f"{len(state.load_trade_log())}/{self.ROBLOX_24H_CAP}")
        total_sent_this_run = 0
        consecutive_too_many_requests = 0

        try:
            total_candidates = len(global_user_priority)
            self._build_cells(global_user_priority, all_candidates)
            ordered_ids = [str(u) for u, _ in global_user_priority]
            if ordered_ids:
                self._avatar_prefetch(ordered_ids)  # first chunk (<=100), rest roll in later
            if self._review_required:
                if not total_candidates:
                    self._set_phase("done", "No matching recipients. Adjust trades or filters and prepare again.")
                    return
                if not self._await_prepared_review(total_candidates):
                    self._mark_remaining("stopped", "Stopped before sending")
                    return
                self.sent_trades = state.load_sent_trades()
                if prune_history():
                    state.save_sent_trades(self.sent_trades)
                hist_sent, _ = self._history_counts()
                sent_base = hist_sent if self.max_trades_from_file else 0
            with self._cells_lock:
                self._status.update(preparing=False, awaiting_review=False)
            if self._stop_event.is_set():
                self._mark_remaining("stopped", "Stopped before sending")
                return
            self._live_candidates = total_candidates
            self.live_webhook("Limdex Trades running",
                              f"Found {total_candidates} users to process.",
                              0x3498DB, force=True)

            cap_wait = 0.0
            if auto:
                hold_wait = max(0.0, hold_wait - (time.monotonic() - hold_estimated_at))
                if hold_wait > self.WARN_THRESHOLD_MIN:
                    self._open_modal("startup", hold_wait_min=hold_wait / 60.0)
                # 24h-cap wait: computed now that cells (send order) are known
                planned = self._planned_send_count()
                c = cap()
                if c is not None:
                    planned = min(planned, max(0, c - sent_base))
                cap_wait = self._calc_cap_wait(planned, time.time())
                # "send up to N" option: largest count whose cap wait fits
                # within the hold floor (0 = start now)
                cap_fit = self._cap_fit(planned, hold_wait)
                if cap_wait > self.WARN_THRESHOLD_MIN:
                    self._open_modal("startup", hold_wait_min=hold_wait / 60.0,
                                     cap_wait_min=cap_wait / 60.0, cap_fit=cap_fit)
                elif self._modal_open():
                    # hold-only popup already open - attach the cap-fit button
                    self._open_modal("startup", cap_fit=cap_fit)
                if cap_wait > 0 or hold_wait > 0:
                    self.print(f"[auto] startup waits - hold: {self._fmt_duration(hold_wait)}, "
                               f"24h cap: {self._fmt_duration(cap_wait)}")
                # resolve the startup popup (blocks only when one is open);
                # warnings disabled = silently wait it out
                if self._modal_open():
                    answer = self._await_modal_answer()
                else:
                    answer = "wait"
                if answer == "cancel":
                    self._mark_remaining("stopped", "Cancelled")
                    self._set_phase("done", "Cancelled at startup warning")
                    return
                if answer == "proceed":
                    hold_wait = cap_wait = 0.0
                if answer == "cap_fit":
                    # the popup button already wrote the new cap via /api/config;
                    # re-derive the wait from it - hold wait stays untouched
                    c = cap()
                    if c is not None:
                        planned = self._planned_send_count()
                        planned = min(planned, max(0, c - sent_base))
                        cap_wait = self._calc_cap_wait(planned, time.time())
                        self.print(f"[auto] cap set to {c} - 24h cap wait now "
                                   f"{self._fmt_duration(cap_wait)}")
                if hold_wait > 0:
                    self._sleep_with_progress(hold_wait, "Waiting for holds to clear")
                remaining_cap = cap_wait - hold_wait
                if remaining_cap > 0:
                    self._sleep_with_progress(remaining_cap,
                                              "Waiting for 24h trade cap window")
            elif isinstance(self.start_time_delay_minutes, (int, float)) and \
                    self.start_time_delay_minutes > 0:
                remaining_delay = self._startup_seconds_left()
                if remaining_delay > 0:
                    self.print(f"Waiting {remaining_delay / 60:.1f} more minutes before sending trades...")
                    self._sleep_with_progress(remaining_delay,
                                              "Waiting before sending trades")

            if self._stop_event.is_set():
                self._mark_remaining("stopped", "Stopped before sending")
                self._set_phase("done", "Stopped")
                return
            if self._prepared_guard and not self._prepared_guard():
                self._mark_remaining("stopped", "Inputs changed")
                self._status["last_error"] = "Trades or run settings changed. Prepare again."
                self._set_phase("done", self._status["last_error"])
                return
            self.print(f"Owner gathering complete - {total_candidates} candidates queued. Beginning trade sends...")
            self._sync_hold_blacklist()
            for i, (user_id, user_data) in enumerate(global_user_priority, 1):
                if self._stop_event.is_set():
                    self.print("Stop requested - halting run.")
                    self._mark_remaining("stopped", "Stopped")
                    self._set_phase("done", "Stopped by user")
                    break
                if ordered_ids and i > self._avatar_upto - 10:
                    self._avatar_prefetch(ordered_ids)  # rolling window: near end of fetched range
                try:
                    username = user_data["username"]
                    oldest_days = user_data["oldest_days"]
                    available_trade_types = user_data["trade_types"]
                    with self._cells_lock:
                        for c in self._cells:
                            c["state"] = "active" if c["user_id"] == str(user_id) else c["state"]
                    self._set_phase("sending", "Sending trades…")
                    self.print(f"\nProcessing user {i}/{len(global_user_priority)}: "
                               f"{username} (oldest item: {oldest_days:.1f} days)")
                    sent_groups_this_user = set()
                    for trade_type_name in available_trade_types:
                        if self._stop_event.is_set():
                            break
                        c = cap()
                        if c is not None and total_sent_this_run + sent_base >= c:
                            self._mark_remaining("dim", "Cap reached")
                            self._set_phase("done", f"Cap reached ({sent_base + total_sent_this_run}/{c})")
                            self.live_webhook(
                                "Trade Cap Reached",
                                f"Sent {sent_base + total_sent_this_run} trades "
                                f"(limit: {c}). Bot stopping.",
                                0xF1C40F, force=True)
                            return
                        if self.only_one_trade_per_tradegroup:
                            current_group, _ = parse_trade_group(trade_type_name)
                            if current_group in sent_groups_this_user:
                                row = self._row(user_id, trade_type_name)
                                if row is not None:
                                    row["status"] = "skipped"
                                    row["detail"] = (
                                        "another offer in this group already sent to this recipient")
                                continue
                        if user_id in all_candidates[trade_type_name]["candidates"]:
                            candidate_info = all_candidates[trade_type_name]["candidates"][user_id]
                            trade_type_desc = all_candidates[trade_type_name]["trade_type"]["description"]
                            self.print(f"  Sending {trade_type_name}: {trade_type_desc}")

                            def status_cb(st, detail="", tn=trade_type_name):
                                row = self._row(user_id, tn)
                                if row is not None:
                                    row["status"] = st
                                    row["detail"] = detail
                                    if st in ("failed", "skipped", "retry"):
                                        # clickable: point at the most recent log line
                                        log_ref = self.log_ref
                                        if log_ref is not None:
                                            row["log_line"] = max(0, len(log_ref) - 1)

                            status_cb("sending")
                            trade_result = self.send_trade(
                                user_id, username, candidate_info["uaids"],
                                trade_type_name, trade_types, dry_run=dry_run,
                                status_cb=status_cb)
                            if trade_result is True:
                                status_cb("sent" if not dry_run else "dryrun",
                                          "would send this trade" if dry_run else "")
                                total_sent_this_run += 1
                                self._status["trades_sent"] = total_sent_this_run
                                self.live_webhook()
                                consecutive_too_many_requests = 0
                                c = cap()
                                if c is not None and total_sent_this_run + sent_base >= c:
                                    self.print(f"\nReached max trades limit ({c}). Stopping trade bot.")
                                    self._mark_remaining("dim", "Cap reached")
                                    self._set_phase("done", f"Cap reached ({sent_base + total_sent_this_run}/{c})")
                                    self.live_webhook(
                                        "Trade Cap Reached",
                                        f"Sent {sent_base + total_sent_this_run} trades "
                                        f"(limit: {c}). Bot stopping.",
                                        0xF1C40F, force=True)
                                    return
                                if self.only_one_trade_per_tradegroup:
                                    current_group, _ = parse_trade_group(trade_type_name)
                                    sent_groups_this_user.add(current_group)
                            elif trade_result == "TOO_MANY_REQUESTS":
                                max_retry_attempts = 10
                                retry_attempt = 0
                                stopped_during_retry = False
                                while trade_result == "TOO_MANY_REQUESTS" and retry_attempt < max_retry_attempts:
                                    if self._stop_event.is_set():
                                        stopped_during_retry = True
                                        status_cb("skipped", "stopped")
                                        break
                                    retry_attempt += 1
                                    consecutive_too_many_requests += 1
                                    if consecutive_too_many_requests >= 5:
                                        status_cb("failed", "persistent rate limiting - run aborted")
                                        self.print("  Too many consecutive rate limits - aborting run.")
                                        self._mark_remaining("dim", "Rate limited")
                                        self._set_phase("done", "Aborted: persistent rate limiting")
                                        return
                                    scope_fn = getattr(self.client, "_trade_rate_scope", None)
                                    wait_time = rate.remaining(scope_fn()) if scope_fn else 0
                                    if wait_time <= 0:
                                        wait_time = rate.backoff(15, retry_attempt - 1)
                                    status_cb("retry", f"rate-limited - retrying in ~{wait_time}s (attempt {retry_attempt}/10)")
                                    self.print(f"  Waiting {wait_time} seconds before retrying...")
                                    self._stoppable_sleep(wait_time)
                                    if self._stop_event.is_set():
                                        stopped_during_retry = True
                                        status_cb("skipped", "stopped")
                                        break
                                    self.print(f"  Retrying {trade_type_name} for {username}...")
                                    status_cb("sending")
                                    trade_result = self.send_trade(
                                        user_id, username, candidate_info["uaids"],
                                        trade_type_name, trade_types, dry_run=dry_run,
                                        status_cb=status_cb)
                                if stopped_during_retry:
                                    break
                                if trade_result is True:
                                    status_cb("sent")
                                    total_sent_this_run += 1
                                    self._status["trades_sent"] = total_sent_this_run
                                    self.live_webhook()
                                    consecutive_too_many_requests = 0
                                    c = cap()
                                    if c is not None and total_sent_this_run + sent_base >= c:
                                        self.print(f"\nReached max trades limit ({c}). Stopping trade bot.")
                                        self._mark_remaining("dim", "Cap reached")
                                        self._set_phase("done", f"Cap reached ({sent_base + total_sent_this_run}/{c})")
                                        return
                                    if self.only_one_trade_per_tradegroup:
                                        current_group, _ = parse_trade_group(trade_type_name)
                                        sent_groups_this_user.add(current_group)
                                elif trade_result == "TOO_MANY_REQUESTS":
                                    status_cb("failed", "gave up after 10 rate-limit retries")
                                    self.print(f"  Giving up on {username} after {max_retry_attempts} rate limit retries")
                            if trade_result == "TRADE_LIMIT":
                                status_cb("failed", "Roblox trade limit reached (code 14)")
                                self.print(f"\nRoblox trade limit reached for {username}. Stopping run.")
                                self._mark_remaining("dim", "Trade limit reached")
                                self._set_phase("done", "Stopped: Roblox trade limit reached")
                                self.live_webhook(
                                    "Roblox Trade Limit Reached",
                                    "Trade sending limited; run stopped.",
                                    0xED4245, force=True)
                                return
                            if self._stop_event.is_set():
                                break
                            self._stoppable_sleep(self.delay_between_trade_types)
                    with self._cells_lock:
                        for c in self._cells:
                            if c["user_id"] == str(user_id) and c["state"] == "active":
                                c["state"] = "done"
                    if i < len(global_user_priority):
                        self._stoppable_sleep(self.delay_between_users)
                except Exception as e:
                    self.print(f"Error processing user {user_id}: {e}")
                    for ln in traceback.format_exc().rstrip().splitlines():
                        self.print(ln)
                    with self._cells_lock:
                        for c in self._cells:
                            if c["user_id"] == str(user_id) and c["state"] == "active":
                                c["state"] = "error"
                    continue

            self.print("\nFinished processing all users.")
            if self._phase != "done":
                self._set_phase("done", f"Done · sent {total_sent_this_run}")
            self.live_webhook(
                "Run Finished",
                f"Processed all {len(global_user_priority)} candidates.\n"
                f"Total trades sent: {total_sent_this_run}",
                0x57F287, force=True)
        except KeyboardInterrupt:
            self.print("\nBot stopped by user.")
            self._mark_remaining("stopped", "Stopped")
            self._set_phase("done", "Stopped by user")
            if not self._review_required:
                self.live_webhook("Bot Stopped", "Stopped manually.",
                                  0x99AAB5, force=True)
        except Exception as e:
            self._status["last_error"] = str(e)
            self.print(f"Error in run loop: {e}")
            for ln in traceback.format_exc().rstrip().splitlines():
                self.print(ln)
            self._mark_remaining("stopped", "Run error")
            self._set_phase("done", f"Error: {e}")
            if not self._review_required:
                self.live_webhook(
                    "Critical Error",
                    f"Unexpected error in the main loop:\n```{str(e)}```",
                    0xED4245, force=True)

    # ---------- background-thread wrapper ----------
    def _await_prepared_review(self, count):
        """Keep the prepared candidates in this worker until an explicit Start."""
        if self._stop_event.is_set():
            return False
        if self._prepared_guard and not self._prepared_guard():
            raise RuntimeError("Trades or run settings changed during preparation. Prepare again.")
        with self._start_lock:
            if not self._review_event.is_set():
                with self._cells_lock:
                    self._phase = "prepared"
                    self._preparation = {"stage": "ready", "completed": count, "total": count}
                    self._summary = f"Ready for review · {count} matched recipients · no trades sent"
                    self._status.update(preparing=False, awaiting_review=True)
        while not self._review_event.wait(0.1):
            if self._stop_event.is_set():
                return False
        if self._stop_event.is_set():
            return False
        if self._prepared_guard and not self._prepared_guard():
            raise RuntimeError("Trades or run settings changed. Prepare again before starting.")
        self._review_required = False
        return True

    def clear_sent_history(self):
        """Clear idle/review history without racing Start or a history writer."""
        with self._start_lock:
            if self._status["running"] and (
                    not self._status.get("awaiting_review")
                    or self._stop_event.is_set() or self._review_event.is_set()):
                raise RuntimeError("Cannot clear sent history while preparing or sending. Wait for review or stop the run.")
            if not state.save_sent_trades({}):
                raise OSError("Could not save cleared sent history")
            # Keep status counts current; the prepared worker also reloads the
            # ledger on Start before applying deduplication and file-based caps.
            self.sent_trades = {}

    def resume_prepared(self):
        with self._start_lock:
            if (not self._status["running"] or not self._review_required or self._phase == "done"
                    or not (self._status.get("awaiting_review") or self._status.get("preparing"))
                    or self._stop_event.is_set() or self._review_event.is_set()):
                raise RuntimeError("No prepared run is ready to start")
            if self._prepared_guard and not self._prepared_guard():
                raise RuntimeError("Trades or run settings changed. Prepare again before starting.")
            with self._cells_lock:
                self._send_started_at = time.monotonic()
                self._status["awaiting_review"] = False
                if not self._status.get("preparing"):
                    self._summary = "Starting prepared run…"
            self._review_event.set()

    def cancel_preparation(self):
        if not self._status.get("awaiting_review"):
            raise RuntimeError("Stop the current run before preparing again")
        self.stop()
        thread = self._thread
        if thread:
            thread.join(timeout=2)
        if self._status["running"]:
            raise RuntimeError("Preparation is still stopping. Try again shortly.")
        self.last_user_priority = None

    def start(self, max_trades_sent=None, dry_run=False, prepare=None,
              wait_for_review=False, prepared_guard=None):
        with self._start_lock:
            if self._status["running"]:
                raise RuntimeError("bot already running")
            self._stop_event.clear()
            self._review_event.clear()
            self._review_required = bool(wait_for_review)
            self._prepared_guard = prepared_guard
            self._send_started_at = None if wait_for_review else time.monotonic()
            self.start_time_delay_minutes = self.cfg["delays"].get("start_time_delay_minutes", 0)
            # let the client's stoppable sleeps bail out early on stop
            previous_stop_check = getattr(self.client, "stop_check", None)
            run_stop_check = self._stop_event.is_set
            self.client.stop_check = run_stop_check
            with self._cells_lock:
                self._recipes = {}
                self._cells = []
                self._avatars = {}
                self._report = []
                self.last_user_priority = None
                self._partial_users.clear()
                self._preview_revision = 0
                self._status.update({"running": True, "started_at": time.time(),
                                     "preparation_id": uuid4().hex if wait_for_review else None,
                                     "trades_sent": 0, "last_error": None,
                                     "preparing": True, "awaiting_review": False})
            self._set_phase("setup", "Preparing run…")
            self._set_preparation("setup")
            self._recipient_exclusions_ready = False

            def _worker():
                try:
                    if prepare and not self._stop_event.is_set():
                        if not self._prepare_recipients_and_inventory(prepare):
                            self._set_phase("done", self._status.get("last_error") or "Setup stopped or incomplete")
                            return
                    if not self._stop_event.is_set():
                        self.run(max_trades_sent=max_trades_sent, dry_run=dry_run, setup_ready=bool(prepare))
                except Exception as e:
                    # run() only guards the send loop; setup failures land here.
                    # last_error alone is invisible in the log panel - write the
                    # line AND the traceback so the death isn't silent.
                    self._status["last_error"] = str(e)
                    self.print(f"Run failed: {e}")
                    for ln in traceback.format_exc().rstrip().splitlines():
                        self.print(ln)
                    self._mark_remaining("stopped", "Run error")
                    self._set_phase("done", f"Error: {e}")
                    if not self._review_required:
                        self.live_webhook(
                            "Critical Error",
                            f"The trade bot run died unexpectedly:\n```{str(e)}```",
                            0xED4245, force=True)
                finally:
                    if self._stop_event.is_set():
                        self._set_phase("done", "Stopped")
                    with self._start_lock:
                        # The client also serves inventory/UI reads while idle.
                        # Keep cancellation active until this worker exits,
                        # then release only the callback owned by this run.
                        if getattr(self.client, "stop_check", None) is run_stop_check:
                            self.client.stop_check = previous_stop_check
                        with self._cells_lock:
                            self._partial_users.clear()
                            if self._status.get("last_error") or (
                                    self._review_required and self._stop_event.is_set()):
                                self.last_user_priority = None
                            self._status.update(running=False, preparing=False,
                                                awaiting_review=False, preparation_id=None)
                        self._review_required = False
                        self._prepared_guard = None

            self._thread = threading.Thread(target=_worker, daemon=True)
            self._thread.start()

    def stop(self):
        self._stop_event.set()

    def _history_counts(self):
        sent, skipped = 0, 0
        for entries in list(self.sent_trades.values()):
            for e in entries:
                is_skip = state.history_view(e)["is_skipped"]
                if is_skip:
                    skipped += 1
                else:
                    sent += 1
        return sent, skipped

    def status(self):
        with self._cells_lock:
            out = dict(self._status, phase=self._phase, summary=self._summary,
                       preparation=dict(self._preparation),
                       preview_revision=self._preview_revision,
                       partial_count=len(self._partial_users),
                       modal_pending=bool(self._modal and not self._modal.get("answer")),
                       can_start=bool(self._status["running"] and self._review_required
                                      and self._phase != "done" and self._send_started_at is None
                                      and not self._stop_event.is_set()),
                       startup_remaining=self._startup_seconds_left() if self._status["running"] else 0,
                       users_preview_ready=getattr(self, "last_user_priority", None) is not None)
        # the status poll (~1/s) used to re-read (and prune-rewrite)
        # trade_log.json every call - a 5s cache keeps the count fresh enough
        now = time.time()
        if now - getattr(self, "_tl_cache_ts", 0.0) > 5:
            self._tl_cache_ts = now
            self._tl_cache_n = len(state.load_trade_log())
        out["trades_24h"] = getattr(self, "_tl_cache_n", 0)
        out["cap_24h"] = self.ROBLOX_24H_CAP
        hist_sent, hist_skipped = self._history_counts()
        out["history_sent"] = hist_sent
        out["history_skipped"] = hist_skipped
        out["data_root"] = str(state.data_dir())
        out["account_id"] = self.your_user_id
        out["cap_scope_warning"] = ("Local success counts exclude unknown "
                                    "outcomes, sends from other data roots, "
                                    "and manual sends")
        return out
