r"""Trade executor - parity port of Trade Bot Main.py run pipeline.

Structural diffs only (per plan):
- trade groups come from the LOCAL store (core.state.load_trade_groups), not Google Sheets
- sharking mode excluded entirely (user decision)
- users.txt written under the app data dir
- background-thread wrapper (start/stop/status/log_tail) for the WebUI
- dry_run flag short-circuits real sends for QA
"""
import json
import os
import re
import threading
import time
import traceback
from collections import defaultdict

from core import state
from core.naming import parse_trade_group


class TradeBotService:
    def __init__(self, client, cfg, log_fn=print):
        self.client = client
        self.cfg = cfg
        self.log = log_fn

        tl = cfg["trading_limits"]
        self.only_one_trade_per_tradegroup = bool(tl.get("only_one_trade_per_tradegroup", True))
        self.default_max_trades = tl.get("max_trades_sent")
        d = cfg["delays"]
        self.start_time_delay_minutes = d.get("start_time_delay_minutes", 0)
        self.delay_between_trade_types = d.get("between_trade_types_seconds", 1)
        self.delay_between_users = d.get("between_users_seconds", 5)
        f = cfg["filters"]
        self.owned_min_days = f.get("owned_since_min_days", 2)
        self.owned_max_days = f.get("owned_since_max_days", 900)
        self.last_online_days = f.get("last_online_max_days", 140)
        self.discord_webhook_url = cfg.get("discord", {}).get("webhook_url", "")

        self.script_start_time = time.time()
        self.item_names_cache = self._load_names_cache()
        self.user_ccids = {}
        self.ccid_on_hold_blacklist = set()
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
        self._stop_event = threading.Event()
        self._status = {"running": False, "started_at": None,
                        "trades_sent": 0, "last_error": None}
        self.log_ref = None  # injected list of log lines (webui); failed rows point into it

        # send-cards UI state (read by jobs_snapshot; mutated only in run())
        self._cells_lock = threading.Lock()
        self._cells = []          # ordered candidate cards
        self._avatars = {}        # str(user_id) -> headshot url
        self._avatar_upto = 0     # users covered by fetched avatar chunks
        self._chips = {}          # trade type name -> search chip text
        self._phase = "idle"      # idle|setup|searching|ready|sending|done
        self._summary = ""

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
            return {
                "phase": self._phase,
                "summary": self._summary,
                "sent": self._status.get("trades_sent", 0),
                "avatars": dict(self._avatars),
                "chips": dict(self._chips),
                "cells": [dict(c, trades=[dict(t) for t in c["trades"]])
                          for c in self._cells],
            }

    def _set_phase(self, phase, summary=None):
        with self._cells_lock:
            self._phase = phase
            if summary is not None:
                self._summary = summary

    def _build_cells(self, global_user_priority, all_candidates):
        # priority comes back as an ordered [(user_id, data), ...] list
        cells = []
        for user_id, u in global_user_priority:
            rows = []
            for tname in u["trade_types"]:
                td = all_candidates.get(tname, {}).get("trade_type", {})
                rows.append({"name": tname, "desc": td.get("description", ""),
                             "status": "queued", "detail": ""})
            cells.append({"user_id": str(user_id), "username": u["username"],
                          "oldest_days": u["oldest_days"], "trades": rows,
                          "state": "queued"})
        with self._cells_lock:
            self._cells = cells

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

    def send_discord_webhook(self, content):
        if self.discord_webhook_url:
            try:
                self.client.send_discord_webhook(self.discord_webhook_url, content)
            except Exception as e:
                self.print(f"Discord webhook failed: {e}")

    # ---------- local groups -> trade types ----------
    def load_local_groups(self):
        groups = state.load_trade_groups()
        configs = {}
        for g in groups:
            name = str(g.get("name", "")).strip()
            if not name:
                continue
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
        return configs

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
            trade_types.append({
                "type": config_name,
                "config_name": config_name,
                "required_items": required_items,
                "description": f"{offering_desc} for {required_desc}",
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
            if raw.get("isOnHold"):
                self.ccid_on_hold_blacklist.add(str(ccid))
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

    def _get_raw_item_owners(self, item_id):
        current_time = time.time()
        if item_id in self.owners_memory_cache:
            cache_time, owners = self.owners_memory_cache[item_id]
            if current_time - cache_time < 3600:
                self._log_hit_once(item_id, len(owners), "memory", cache_time)
                return owners
        cache_file = state.store_path(os.path.join("item caches", f"owners_cache_{item_id}.json"))
        if os.path.exists(cache_file):
            try:
                with open(cache_file, "r") as fh:
                    cache_data = json.load(fh)
                    cache_time = cache_data.get("timestamp", 0)
                    if current_time - cache_time < 3600:
                        all_owners = cache_data.get("owners", [])
                        self.owners_memory_cache[item_id] = (cache_time, all_owners)
                        self._log_hit_once(item_id, len(all_owners), "disk", cache_time)
                        return all_owners
            except (json.JSONDecodeError, KeyError):
                pass
        self.print(f"[owners] {self._item_name(item_id)} ({item_id}): fetching fresh data...")
        try:
            owners = self._get_item_owners_api(item_id)
        except Exception as e:
            self.print(f"API fetch failed for item {item_id}: {e}")
            return []
        self.owners_memory_cache[item_id] = (current_time, owners)
        try:
            os.makedirs(os.path.dirname(cache_file), exist_ok=True)
            with open(cache_file, "w") as fh:
                json.dump({"timestamp": current_time, "owners": owners}, fh, indent=2)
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

    def get_item_owners(self, item_id, min_days=None, max_days=None, max_users=None, required_qty=1):
        if min_days is None:
            min_days = self.owned_min_days
        if max_days is None:
            max_days = self.owned_max_days
        all_owners = self._get_raw_item_owners(item_id)
        filtered_for_config = [
            o for o in all_owners
            if o["last_online_days"] <= self.last_online_days
            and (min_days <= o["days_owned"] < max_days)
        ]
        owners = filtered_for_config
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
    def find_candidates_for_trade_type(self, trade_type):
        required_items = trade_type["required_items"]
        candidates_set = None
        all_filtered_users = {}
        single_item = len(required_items) == 1 and list(required_items.values())[0] == 1
        for asset_id, qty in required_items.items():
            owners = (self.get_item_owners(asset_id, required_qty=qty, max_users=100)
                      if single_item else self.get_item_owners(asset_id, required_qty=qty))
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
        return final_candidates

    def find_candidates(self, trade_types):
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
        self.print(f"[owners] Gathering owners for {total} unique item(s) "
                   f"across {len(trade_types)} trade group(s)...")
        stopped = False
        for i, asset_id in enumerate(unique_ids, 1):
            self._set_phase("searching",
                            f"Gathering owners {i}/{total} items "
                            f"({self._item_name(asset_id)})")
            if self._stop_event.is_set():
                self.print("Stop requested - halting candidate search.")
                stopped = True
                break
            try:
                self.get_item_owners(asset_id)
            except Exception as e:
                self.print(f"[owners] {self._item_name(asset_id)} "
                           f"({asset_id}): fetch failed ({e})")
        if not stopped:
            self._set_phase("searching", "Matching combinations...")
            self.print("[owners] Owner gathering complete - matching combinations...")

        # Phase 2: intersections run on the warm cache - no network.
        all_candidates = {}
        eligible = 0
        for trade_type in trade_types:
            with self._cells_lock:
                self._chips[trade_type["type"]] = "matching..."
            cands = self.find_candidates_for_trade_type(trade_type)
            all_candidates[trade_type["type"]] = {
                "trade_type": trade_type,
                "candidates": cands,
            }
            if cands:
                eligible += 1
            with self._cells_lock:
                self._chips[trade_type["type"]] = f"{len(cands)} owners"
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
            user_id_str = str(user_id)
            available_trade_types = []
            for trade_type_name in user_data["all_trade_types"]:
                sent = self.sent_trades.get(user_id_str, [])
                if "*" in sent or trade_type_name in sent:
                    continue
                available_trade_types.append(trade_type_name)
            if self.only_one_trade_per_tradegroup:
                sent = self.sent_trades.get(user_id_str, [])
                sent_groups = set()
                for sent_trade_type in sent:
                    if sent_trade_type != "*":
                        group, _ = parse_trade_group(sent_trade_type)
                        sent_groups.add(group)
                filtered_types = []
                for t in available_trade_types:
                    group, importance = parse_trade_group(t)
                    if group in sent_groups:
                        continue
                    filtered_types.append(t)
                filtered_types.sort(key=lambda t: parse_trade_group(t)[1])
                deduped_types = []
                seen_groups = set()
                for t in filtered_types:
                    group, _ = parse_trade_group(t)
                    if group in seen_groups:
                        continue
                    seen_groups.add(group)
                    deduped_types.append(t)
                available_trade_types = deduped_types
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
            cached = self.client.fetch_cloud_v2_inventory(user_id)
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

    def send_trade(self, target_user_id, target_username, target_uaids, trade_type,
                   trade_types, dry_run=False, status_cb=None):
        user_id_str = str(target_user_id)
        if self.only_one_trade_per_tradegroup:
            current_group, _ = parse_trade_group(trade_type)
            prior = self.sent_trades.get(user_id_str, [])
            for prev in prior:
                prev_group, _ = parse_trade_group(prev)
                if prev_group == current_group:
                    self.print(f"Already sent a trade in group {current_group} to {target_username}")
                    if status_cb: status_cb("skipped", f"already sent a trade in group {current_group}")
                    return False
        if user_id_str in self.sent_trades and (
                trade_type in self.sent_trades[user_id_str]
                or f"{trade_type}:SKIPPED" in self.sent_trades[user_id_str]):
            self.print(f"Already sent or skipped trade {trade_type} to {target_username}")
            if status_cb: status_cb("skipped", "already sent or skipped earlier")
            return False

        trade_type_info = next((t for t in trade_types if t["type"] == trade_type), None)
        if not trade_type_info:
            self.print(f"Trade type {trade_type} not found")
            if status_cb: status_cb("failed", "trade type not found")
            return False
        config = self.load_local_groups()[trade_type_info["config_name"]]
        offering_items = config["offering_items"]
        offer_robux = config.get("offering_robux", 0)
        req_robux = config.get("required_robux", 0)

        if dry_run:
            self.print(f"[DRY RUN] would send {trade_type} to {target_username} "
                       f"(uaids {target_uaids})")
            return True

        target_inv = self._target_inventory(target_user_id)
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

        offer_ccids = []
        ccid_labels = {}
        for ua_, cc_ in zip(target_uaids, target_ccids):
            ccid_labels[cc_] = f"uaid {ua_} (from {target_username})"
        for asset_id, item_info in offering_items.items():
            required_qty = item_info.get("qty", 0)
            picked = self._pick_ccids(asset_id, required_qty)
            if picked is None:
                name = item_info.get("name", str(asset_id))
                self.print(f"Insufficient available CCIDs for {name} (need {required_qty})")
                if status_cb: status_cb("skipped", f"insufficient copies of {name}")
                return False
            offer_ccids.extend(picked)
            for c in picked:
                ccid_labels[c] = f"{self._item_name(asset_id)} (your offer)"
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

        def record_sent(u, t):
            self.sent_trades.setdefault(str(u), []).append(t)
            state.save_sent_trades(self.sent_trades)

        def record_skipped(u, t):
            self.sent_trades.setdefault(str(u), []).append(f"{t}:SKIPPED")
            state.save_sent_trades(self.sent_trades)

        self.print(f"[send] {trade_type} -> {target_username}: "
                   f"{self._describe_trade(offering_items, trade_type_info['required_items'], 'up' if str(trade_type).startswith('Up') else 'down')}")
        try:
            prior_len = len(self.sent_trades.get(user_id_str, []))
            result = self.client.execute_trade_send(
                payload, target_username, user_id_str, trade_type,
                record_sent=record_sent, record_skipped=record_skipped,
                ccid_labels=ccid_labels)
            if result is not True and status_cb:
                # False covers hard failures AND privacy/on-hold skips; the
                # SKIPPED marker the client records tells them apart.
                history = self.sent_trades.get(user_id_str, [])
                if len(history) > prior_len and f"{trade_type}:SKIPPED" in history:
                    status_cb("skipped", "recipient privacy or on-hold item")
                else:
                    status_cb("failed", "trade rejected (see log)")
            return result
        except Exception as e:
            self.print(f"Trade {trade_type} exception for {target_username}: {e}")
            traceback.print_exc()
            if status_cb: status_cb("failed", f"exception: {e}")
            return False

    # ---------- run loop (parity of Main.run minus sharking/sheets) ----------
    def run(self, max_trades_sent=None, dry_run=False):
        self.print("Starting trading bot...")
        if max_trades_sent is None:
            # fall back to the configured cap (UI may not pass one explicitly)
            max_trades_sent = self.default_max_trades
        with self._cells_lock:
            self._cells = []
            self._avatars = {}
            self._avatar_upto = 0
            self._chips = {}
            self._summary = ""
        self._set_phase("setup")
        self.send_discord_webhook("🚀 **Trade Bot Started**\nInitializing run...")

        self.your_user_id = self.client.get_user_id()
        if not self.your_user_id:
            self.print("Setup incomplete: could not resolve authenticated user.")
            self._set_phase("done", "Setup failed - could not resolve authenticated user")
            return
        self._validate_opt_secret()
        self._cleanup_old_cache_files()
        self.sent_trades = state.load_sent_trades()
        self._target_inv_cache.clear()
        self._owners_hit_logged.clear()
        self.fetch_own_inventory()
        self.filter_blacklisted_ccids()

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
        total_trades = sum(len(v) for v in self.sent_trades.values())
        self.print(f"Loaded {total_trades} previously sent trades across "
                   f"{len(self.sent_trades)} users")
        self.print(f"Max trades limit: {max_trades_sent}")
        total_sent_this_run = 0
        consecutive_too_many_requests = 0

        try:
            all_candidates = self.find_candidates(trade_types)
            global_user_priority = self.get_global_user_priority(all_candidates)
            total_candidates = len(global_user_priority)
            self._build_cells(global_user_priority, all_candidates)
            ordered_ids = [str(u) for u in global_user_priority]
            if ordered_ids:
                self._avatar_prefetch(ordered_ids)  # first chunk (<=100), rest roll in later
            self.send_discord_webhook(f"✅ **Candidates Found**\nFound {total_candidates} users to process.")

            if self.start_time_delay_minutes > 0:
                elapsed_minutes = (time.time() - self.script_start_time) / 60
                remaining_delay = max(0, self.start_time_delay_minutes * 60 / 60 - elapsed_minutes)
                if remaining_delay > 0:
                    self.print(f"Waiting {remaining_delay:.1f} more minutes before sending trades...")
                    time.sleep(remaining_delay * 60)

            self.print(f"Owner gathering complete - {total_candidates} candidates queued. Beginning trade sends...")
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
                    self._set_phase("sending")
                    self.print(f"\nProcessing user {i}/{len(global_user_priority)}: "
                               f"{username} (oldest item: {oldest_days:.1f} days)")
                    sent_groups_this_user = set()
                    for trade_type_name in available_trade_types:
                        if self._stop_event.is_set():
                            break
                        if self.only_one_trade_per_tradegroup:
                            current_group, _ = parse_trade_group(trade_type_name)
                            if current_group in sent_groups_this_user:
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
                                consecutive_too_many_requests = 0
                                if max_trades_sent is not None and total_sent_this_run >= max_trades_sent:
                                    self.print(f"\nReached max trades limit ({max_trades_sent}). Stopping trade bot.")
                                    self._mark_remaining("dim", "Cap reached")
                                    self._set_phase("done", f"Cap reached ({max_trades_sent} sent)")
                                    self.send_discord_webhook(
                                        f"🛑 **Trade Cap Reached**\nSent {total_sent_this_run} trades "
                                        f"(limit: {max_trades_sent}). Bot stopping.")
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
                                    wait_time = 15 + (retry_attempt - 1) * 5
                                    status_cb("retry", f"rate-limited - retrying in ~{wait_time}s (attempt {retry_attempt}/10)")
                                    self.print(f"  Waiting {wait_time} seconds before retrying...")
                                    self._stoppable_sleep(wait_time)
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
                                    consecutive_too_many_requests = 0
                                    if max_trades_sent is not None and total_sent_this_run >= max_trades_sent:
                                        self.print(f"\nReached max trades limit ({max_trades_sent}). Stopping trade bot.")
                                        self._mark_remaining("dim", "Cap reached")
                                        self._set_phase("done", f"Cap reached ({max_trades_sent} sent)")
                                        return
                                elif trade_result == "TOO_MANY_REQUESTS":
                                    status_cb("failed", "gave up after 10 rate-limit retries")
                                    self.print(f"  Giving up on {username} after {max_retry_attempts} rate limit retries")
                            elif trade_result == "TRADE_LIMIT":
                                status_cb("failed", "Roblox trade limit reached (code 14)")
                                self.print(f"\nRoblox trade limit reached for {username}. Stopping run.")
                                self._mark_remaining("dim", "Trade limit reached")
                                self._set_phase("done", "Stopped: Roblox trade limit reached")
                                self.send_discord_webhook(
                                    "🛑 **Roblox Trade Limit Reached**\nDaily cap hit - run stopping.")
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
                    traceback.print_exc()
                    with self._cells_lock:
                        for c in self._cells:
                            if c["user_id"] == str(user_id) and c["state"] == "active":
                                c["state"] = "error"
                    continue

            self.print("\nFinished processing all users.")
            if self._phase != "done":
                self._set_phase("done", f"Done · sent {total_sent_this_run}")
            self.send_discord_webhook(
                f"🏁 **Run Finished**\nProcessed all {len(global_user_priority)} candidates.\n"
                f"Total trades sent: {total_sent_this_run}")
        except KeyboardInterrupt:
            self.print("\nBot stopped by user.")
            self._mark_remaining("stopped", "Stopped")
            self._set_phase("done", "Stopped by user")
            self.send_discord_webhook("🛑 **Bot Stopped**\nUser manually stopped the bot.")
        except Exception as e:
            self.print(f"Error in run loop: {e}")
            self._mark_remaining("stopped", "Run error")
            self._set_phase("done", f"Error: {e}")
            self.send_discord_webhook(
                f"🚨 **Critical Error**\nAn unexpected error occurred in the main loop:\n```{str(e)}```")
            traceback.print_exc()

    # ---------- background-thread wrapper ----------
    def start(self, max_trades_sent=None, dry_run=False):
        if self._status["running"]:
            raise RuntimeError("bot already running")
        self._stop_event.clear()
        # let the client's stoppable sleeps bail out early on stop
        self.client.stop_check = lambda: self._stop_event.is_set()
        self._status.update({"running": True, "started_at": time.time(),
                             "trades_sent": 0, "last_error": None})

        def _worker():
            try:
                self.run(max_trades_sent=max_trades_sent, dry_run=dry_run)
            except Exception as e:
                self._status["last_error"] = str(e)
            finally:
                self._status["running"] = False

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()

    def status(self):
        with self._cells_lock:
            return dict(self._status, phase=self._phase, summary=self._summary)

    def log_tail(self, n=50):
        return []
