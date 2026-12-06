"""Upgrade finder - ported from Trade Maker\\Trade Makers\\Upgrade Maker\\rolimons_upgrade_finder.py.

Strict parity port of RolimonsUpgradeFinder core logic (lines 66-660):
same filters, same robux-group math, same superset prevention, same
best-per-target replacement rules. Differences are structural only:
- data comes from core.roblox_api.RobloxClient (shared sessions) instead of
  ad-hoc requests calls;
- custom_values.txt / target_values.txt live in the app data dir;
- gate exclusions (ccid_gate store) are merged into blacklisted_ccids
  BEFORE the inventory scan (plan todo 7);
- results carry Up-named groups (core.naming.up_name) instead of txt export.

REAL Rolimons V3 values are used for targeting - typed per-item values are a
combo-finder-only concept and never feed this finder.
"""

import os
import time
from decimal import Decimal
from itertools import combinations
from collections import Counter
from bisect import bisect_left, bisect_right

from core import state
from core.naming import up_name, preferred_acronym
from core.pricing import basis_amount
from finders.drop_detection import apply_drop_detection


def _inventory_combinations(inventory, count):
    """Unique asset recipes in the physical-copy scan's first-encounter order."""
    if inventory != sorted(inventory):
        # Preserve first-winner ties for callers supplying unsorted copy lists.
        seen = set()
        for combo in combinations(inventory, count):
            ids = tuple(sorted(combo))
            if ids not in seen:
                seen.add(ids)
                yield ids
        return
    available = Counter(inventory)
    ids = list(available)
    if len(ids) == len(inventory):
        yield from combinations(inventory, count)
        return
    prefix = []
    def visit(start, remaining):
        if not remaining:
            yield tuple(prefix)
            return
        for i in range(start, len(ids)):
            item_id = ids[i]
            if available[item_id]:
                available[item_id] -= 1
                prefix.append(item_id)
                yield from visit(i, remaining - 1)
                prefix.pop()
                available[item_id] += 1
    if len(inventory) >= count:
        yield from visit(0, count)

try:
    from tqdm import tqdm
except ImportError:  # pragma: no cover
    tqdm = None

# Data indices into Rolimons V3 itemdetails arrays (source lines 57-62).
IDX_NAME = 0
IDX_ACRONYM = 1
IDX_RAP = 2
IDX_VALUE = 3
IDX_DEMAND = 5
IDX_PROJECTED = 7

REQUEST_TIMEOUT = 30
MAX_RETRIES = 3
RETRY_DELAY = 2

# webui injects dual_log so finder output reaches the UI log too (not just
# app.log); bare `log(...)` calls below resolve here at call time.
log = print


# ---------------------------------------------------------------------------
# Value override files (data dir; source lines 98-168)
# ---------------------------------------------------------------------------

_CUSTOM_HEADER = "# Format: ASSETID:VALUE\n# Example: 35000:40000\n"
_TARGET_HEADER = "# Format: ASSETID:AIM_VALUE\n# Example: 35000:40000\n"


def _ensure_override_file(path, header):
    if not os.path.exists(path):
        try:
            with open(path, "w") as f:
                f.write(header)
        except Exception:
            pass


def load_custom_values(data_dir):
    """ASSETID:VALUE int overrides for GIVE items (source _load_custom_values)."""
    path = os.path.join(data_dir, "custom_values.txt")
    _ensure_override_file(path, _CUSTOM_HEADER)
    vals = {}
    try:
        with open(path, "r") as f:
            for line in f:
                line = line.split("#")[0].strip()
                if not line:
                    continue
                parts = line.split(":")
                if len(parts) == 2:
                    try:
                        vals[int(parts[0].strip())] = int(parts[1].strip())
                    except ValueError:
                        pass
        if vals:
            log(f"Loaded {len(vals)} custom values from custom_values.txt")
    except Exception as e:
        log(f"Error loading custom values: {e}")
    return vals


def load_target_values(data_dir):
    """ASSETID:AIM_VALUE float overrides for GET targets (source _load_target_values)."""
    path = os.path.join(data_dir, "target_values.txt")
    _ensure_override_file(path, _TARGET_HEADER)
    vals = {}
    try:
        with open(path, "r") as f:
            for line in f:
                line = line.split("#")[0].strip()
                if not line:
                    continue
                parts = line.split(":")
                if len(parts) == 2:
                    try:
                        vals[int(parts[0].strip())] = float(parts[1].strip())
                    except ValueError:
                        pass
        if vals:
            log(f"Loaded {len(vals)} custom target values from target_values.txt")
    except Exception as e:
        log(f"Error loading target values: {e}")
    return vals


# ---------------------------------------------------------------------------
# Pure helpers (verbatim semantics)
# ---------------------------------------------------------------------------

def parse_percentage_range(range_str, *, decimal=False):
    """'5-7%' -> (0.05, 0.07); single value -> (v, v); garbage -> (0.0, 0.0)."""
    try:
        number = Decimal if decimal else float
        divisor = Decimal(100) if decimal else 100.0
        parts = [s.strip().replace("%", "") for s in str(range_str).split("-")]
        if len(parts) == 1:
            val = number(parts[0]) / divisor
            return (val, val)
        elif len(parts) == 2:
            v1, v2 = number(parts[0]) / divisor, number(parts[1]) / divisor
            return (min(v1, v2), max(v1, v2))
    except Exception:
        pass
    return (0.0, 0.0)


class _Finder:
    """Port of RolimonsUpgradeFinder internals; fields mirror the source."""

    def __init__(self, ucfg, rolimons_items, user_inventory,
                 custom_values, target_values, give_value_sources=None,
                 basis="rolimons_value", pricing_snapshot=None):
        self.user_id = None  # inventory already fetched by caller
        self.upgrade_targets = ucfg.get("upgrade_targets", {})
        self.blacklisted_ids = set(ucfg.get("blacklisted_ids", []))
        self.whitelisted_ids = set(ucfg.get("whitelisted_ids", []))
        self.include_unassigned = ucfg.get("include_unassigned_demand", False)
        self.prioritize_rap = ucfg.get("prioritize_rap_over_demand", False)
        self.exclude_bundles = ucfg.get("exclude_bundles", True)
        raw_max = ucfg.get("max_target_value")
        self.max_target_value = basis_amount(raw_max, basis) if raw_max is not None else None
        if basis == "routility_usd":
            self.max_item_percentage = Decimal(str(ucfg.get("max_item_percentage", 100))) / Decimal(100)
        else:
            self.max_item_percentage = float(ucfg.get("max_item_percentage", 100)) / 100.0
        self.superset_prevention = ucfg.get("superset_prevention", True)
        self.robux = ucfg.get("robux", 0)
        self.robux_group_amount = ucfg.get("robux_group_amount", 100)
        self.max_robux_groups = (
            self.robux // self.robux_group_amount if self.robux_group_amount > 0 else 0
        )
        self.robux_tolerance_pct = ucfg.get("robux_tolerance_pct", 10)
        self.verbose = False

        self.custom_values = custom_values
        self.target_values = target_values
        self.give_value_sources = (
            dict(give_value_sources) if give_value_sources is not None
            else {i: "custom_values.txt" for i in custom_values})
        self.basis = basis
        self.pricing_snapshot = pricing_snapshot or {}
        self.is_usd = basis == "routility_usd"
        self.zero = Decimal(0) if self.is_usd else 0.0
        self.one = Decimal(1) if self.is_usd else 1.0

        self.rolimons_items = rolimons_items
        self.sorted_rolimons_values = []
        self.sorted_values_only = []
        self.user_inventory = user_inventory
        self.best_upgrades = {}
        self.valid_subsets = {}

    def log(self, msg):
        if self.verbose:
            log(msg)

    def get_item_give_value(self, item_id):
        return self.custom_values.get(item_id, self.rolimons_items[item_id]["value"])

    def get_item_give_source(self, item_id):
        if item_id in self.give_value_sources:
            return self.give_value_sources[item_id]
        if self.basis != "rolimons_value":
            return self.basis
        return ("rolimons_value" if self.rolimons_items[item_id]["is_valued"]
                else "rolimons_rap")

    def rebuild_sorted_targets(self):
        items_list = [
            it for it in self.rolimons_items.values()
            if not (self.exclude_bundles and it["is_bundle"])
        ]
        self.sorted_rolimons_values = sorted(items_list, key=lambda x: x["value"])
        self.sorted_values_only = [x["value"] for x in self.sorted_rolimons_values]

    def apply_drop_detection_to_targets(self, dd_config, status=None, value_tiers=None):
        """Source lines 348-390: filters the TARGET pool only."""
        if not dd_config.get("enabled", False):
            self.log("Drop detection is disabled in config. Skipping.")
        filtered = apply_drop_detection(
            items=self.rolimons_items,
            dd_config=dd_config,
            already_blacklisted=self.blacklisted_ids,
            status=status,
            value_tiers=value_tiers,
        )
        removed_ids = set(self.rolimons_items.keys()) - set(filtered.keys())
        # names of what drop detection removed - surfaced by the send-tab export
        self.last_dd_dropped_names = sorted(
            self.rolimons_items[k]["name"] for k in removed_ids)
        if removed_ids:
            remaining = [item for item in self.sorted_rolimons_values
                         if item["id"] not in removed_ids]
            self.sorted_rolimons_values = remaining
            self.sorted_values_only = [x["value"] for x in remaining]
            self.log(
                f"[Drop Detection] Target pool reduced by {len(removed_ids):,} items. "
                f"{len(remaining):,} potential targets remain."
            )

    def _robux_value(self, amount):
        if not self.is_usd:
            return amount
        conversion = self.pricing_snapshot.get("conversion", {})
        rate = Decimal(str(conversion.get("usd_per_1000", "0")))
        return Decimal(amount) * (rate / Decimal(1000))

    def find_items_in_value_range(self, min_val, max_val):
        start_idx = bisect_left(self.sorted_values_only, min_val)
        end_idx = bisect_right(self.sorted_values_only, max_val)
        return self.sorted_rolimons_values[start_idx:end_idx]

    def find_upgrades(self):
        """Original valuation/winner rules, visiting each available recipe once."""
        target_4_str = self.upgrade_targets.get("4_items", "0-0%")
        min_4, max_4 = parse_percentage_range(target_4_str, decimal=self.is_usd)
        divisor = Decimal(2) if self.is_usd else 2.0
        one = Decimal(1) if self.is_usd else 1.0
        eps_small = Decimal("0.000001") if self.is_usd else 1e-6
        eps_tie = Decimal("0.0001") if self.is_usd else 0.0001
        avg_pct_4 = (min_4 + max_4) / divisor

        for count in [3, 4]:
            key = f"{count}_items"
            target_str = self.upgrade_targets.get(key)
            if not target_str:
                continue

            min_overpay, max_overpay = parse_percentage_range(
                str(target_str), decimal=self.is_usd)
            avg_pct_N = (min_overpay + max_overpay) / divisor
            margin_N = (max_overpay - min_overpay) / divisor

            self.log(
                f"\nProcessing {count}-item upgrades "
                f"(Overpay: {min_overpay*100:.1f}% - {max_overpay*100:.1f}%)..."
            )

            if len(self.user_inventory) < count:
                continue

            inv_combos = _inventory_combinations(self.user_inventory, count)
            if tqdm:
                inv_combos = tqdm(inv_combos, desc=f"Scanning {count}-item combos",
                                  disable=not self.verbose)

            combo_matches = 0

            for combo_ids in inv_combos:
                total_value = sum(self.get_item_give_value(i) for i in combo_ids)

                if self.max_item_percentage < 1.0:
                    max_allowed_val = total_value * self.max_item_percentage
                    if any(self.get_item_give_value(i) > max_allowed_val for i in combo_ids):
                        continue

                max_robux = self.max_robux_groups * self.robux_group_amount
                max_robux_value = self._robux_value(max_robux)
                target_val_min = total_value / (one + max_overpay)
                target_val_max = (total_value + max_robux_value) / (one + min_overpay)

                potential_targets = self.find_items_in_value_range(target_val_min, target_val_max)

                targets_to_evaluate = []
                for target in potential_targets:
                    if target["id"] not in self.target_values:
                        targets_to_evaluate.append((target, False))

                for custom_id, base_aim_value in self.target_values.items():
                    if custom_id not in self.rolimons_items:
                        continue

                    adjustment_pct = avg_pct_N - avg_pct_4
                    adjusted_aim_value = base_aim_value * (one + adjustment_pct)
                    lower_bound = adjusted_aim_value * (one - margin_N)
                    upper_bound = adjusted_aim_value * (one + margin_N)

                    if total_value + max_robux_value < lower_bound:
                        continue
                    if total_value > upper_bound:
                        continue

                    target_obj = self.rolimons_items[custom_id]
                    if self.exclude_bundles and target_obj.get("is_bundle", False):
                        continue

                    targets_to_evaluate.append((target_obj, True))

                for target, is_custom in targets_to_evaluate:
                    target_id = target["id"]

                    # Superset prevention
                    if count == 4 and self.superset_prevention:
                        if target_id in self.valid_subsets:
                            current_set = frozenset(combo_ids)
                            if any(subset.issubset(current_set)
                                   for subset in self.valid_subsets[target_id]):
                                continue

                    # Demand filter on target
                    if not self.include_unassigned and target["demand"] == -1:
                        continue

                    # Max target value filter
                    if self.max_target_value is not None and target["value"] > self.max_target_value:
                        continue

                    # Whitelist/blacklist on target
                    if self.whitelisted_ids:
                        if target["id"] not in self.whitelisted_ids:
                            continue
                    elif target["id"] in self.blacklisted_ids:
                        continue

                    give_rap_sum = sum(
                        self.rolimons_items[i].get("rap", 0) for i in combo_ids
                    )

                    robux_added = 0
                    if not is_custom:
                        items_only_overpay = (total_value / target["value"]) - one

                        if items_only_overpay < min_overpay - (Decimal("1e-7") if self.is_usd else 1e-7):
                            mid_overpay = (min_overpay + max_overpay) / divisor
                            robux_needed = target["value"] * (one + mid_overpay) - total_value
                            robux_group_value = self._robux_value(self.robux_group_amount)
                            if self.robux_group_amount > 0 and robux_group_value > 0:
                                groups_to_add = int(robux_needed // robux_group_value)
                                groups_used = min(max(0, groups_to_add), self.max_robux_groups)
                                robux_added = groups_used * self.robux_group_amount

                                max_robux_by_rap = int(0.5 * give_rap_sum)
                                if robux_added > max_robux_by_rap:
                                    robux_added = (
                                        max_robux_by_rap // self.robux_group_amount
                                    ) * self.robux_group_amount

                        actual_overpay = ((total_value + self._robux_value(robux_added)) / target["value"]) - one

                        if actual_overpay < min_overpay - eps_small or actual_overpay > max_overpay + eps_small:
                            continue
                    else:
                        base_aim_value = self.target_values[target_id]
                        adjustment_pct = avg_pct_N - avg_pct_4
                        adjusted_aim_value = base_aim_value * (one + adjustment_pct)
                        lower_bound = adjusted_aim_value * (one - margin_N)
                        upper_bound = adjusted_aim_value * (one + margin_N)

                        if total_value < adjusted_aim_value:
                            robux_needed = adjusted_aim_value - total_value
                            robux_group_value = self._robux_value(self.robux_group_amount)
                            if self.robux_group_amount > 0 and robux_group_value > 0:
                                groups_to_add = int(robux_needed // robux_group_value)
                                groups_used = min(max(0, groups_to_add), self.max_robux_groups)
                                robux_added = groups_used * self.robux_group_amount

                                max_robux_by_rap = int(0.5 * give_rap_sum)
                                if robux_added > max_robux_by_rap:
                                    robux_added = (
                                        max_robux_by_rap // self.robux_group_amount
                                    ) * self.robux_group_amount

                        final_give_value = total_value + self._robux_value(robux_added)
                        if not (lower_bound - eps_small <= final_give_value <= upper_bound + eps_small):
                            continue

                        actual_overpay = (final_give_value / adjusted_aim_value) - one

                    avg_demand = sum(
                        self.rolimons_items[i]["demand"] for i in combo_ids
                    ) / len(combo_ids)

                    new_entry = {
                        "give_ids": list(combo_ids),
                        "get_id": target["id"],
                        "give_value": total_value + self._robux_value(robux_added),
                        "get_value": target["value"],
                        "overpay_pct": actual_overpay,
                        "market_overpay_pct": (total_value + self._robux_value(robux_added))
                                              / target["value"] - one,
                        "target_aim": base_aim_value if is_custom else None,
                        "adjusted_target_aim": (adjusted_aim_value
                                                if is_custom else None),
                        "target_window": ([lower_bound, upper_bound]
                                          if is_custom else None),
                        "avg_demand": avg_demand,
                        "give_rap": give_rap_sum,
                        "target_demand": target["demand"],
                        "robux_added": robux_added,
                    }

                    # Track valid subset for 4-item superset prevention
                    if count == 3 and self.superset_prevention:
                        if target_id not in self.valid_subsets:
                            self.valid_subsets[target_id] = []
                        self.valid_subsets[target_id].append(frozenset(combo_ids))

                    if target_id not in self.best_upgrades:
                        self.best_upgrades[target_id] = new_entry
                        combo_matches += 1
                    else:
                        existing = self.best_upgrades[target_id]
                        is_better = False

                        new_robux = robux_added
                        old_robux = existing.get("robux_added", 0)

                        robux_diff = abs(new_robux - old_robux)
                        max_robux_val = max(new_robux, old_robux)
                        robux_pct_diff = Decimal(0) if self.is_usd else 0.0
                        if max_robux_val > 0:
                            if self.is_usd:
                                robux_pct_diff = Decimal(robux_diff) / Decimal(max_robux_val) * Decimal(100)
                            else:
                                robux_pct_diff = (robux_diff / max_robux_val) * 100.0

                        if robux_diff > 0 and robux_pct_diff > self.robux_tolerance_pct:
                            if new_robux < old_robux:
                                is_better = True
                        else:
                            new_count = len(new_entry["give_ids"])
                            old_count = len(existing["give_ids"])

                            if new_count > old_count:
                                is_better = True
                            elif new_count == old_count:
                                if actual_overpay < existing["overpay_pct"] - eps_tie:
                                    is_better = True
                                elif abs(actual_overpay - existing["overpay_pct"]) < eps_tie:
                                    if avg_demand < existing["avg_demand"]:
                                        is_better = True
                                    elif avg_demand == existing["avg_demand"]:
                                        if give_rap_sum < existing["give_rap"]:
                                            is_better = True

                        if is_better:
                            self.best_upgrades[target_id] = new_entry

            self.log(f"Found {combo_matches} potential unique target upgrades.")

    def _result_sort_key(self, x):
        """Parity of source sort_key (lines 688-695): export ordering."""
        count = len(x["give_ids"])
        if self.prioritize_rap:
            return (-count, -x["get_value"], -x["target_demand"],
                    x["give_rap"], x["avg_demand"])
        return (-count, -x["get_value"], -x["target_demand"],
                x["avg_demand"], x["give_rap"])

    def build_results(self):
        """Best-per-target entries -> editable result dicts with Up-ranked names,
        ordered like the original exports (sort_key parity)."""
        ranked = sorted(self.best_upgrades.items(),
                        key=lambda kv: self._result_sort_key(kv[1]))
        ranks = {}
        results = []
        for get_id, entry in ranked:
            item = self.rolimons_items[get_id]
            ranks[get_id] = ranks.get(get_id, 0) + 1
            results.append({
                "group_name": up_name({"name": item["name"], "acronym": item["acronym"]},
                                      ranks[get_id]),
                "get_id": get_id,
                "get_name": item["name"],
                "give_ids": list(entry["give_ids"]),
                "give_names": [self.rolimons_items[i]["name"] for i in entry["give_ids"]],
                "give_value": entry["give_value"],
                "get_value": entry["get_value"],
                "overpay_pct": entry["overpay_pct"],
                "avg_demand": entry["avg_demand"],
                "give_rap": entry["give_rap"],
                "get_rap": item.get("rap"),
                "get_is_rap_only": not item["is_valued"],
                "give_pricing": [
                    {"id": i, "name": self.rolimons_items[i]["name"],
                     "quantity": n,
                     "effective_value": self.get_item_give_value(i),
                     "source": self.get_item_give_source(i),
                     "is_rap_only": not self.rolimons_items[i]["is_valued"]}
                    for i, n in Counter(entry["give_ids"]).items()
                ],
                "market_overpay_pct": entry["market_overpay_pct"],
                "target_aim": entry["target_aim"],
                "adjusted_target_aim": entry["adjusted_target_aim"],
                "target_window": entry["target_window"],
                "target_demand": entry["target_demand"],
                "robux_added": entry["robux_added"],
            })
        return results


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def build_rolimons_pool(details, exclude_bundles=True, bundle_ids=None):
    """Source fetch_rolimons_data parsing (lines 200-246) minus the HTTP call.

    Accepts BOTH shapes: the unmerged {'assets':{}, 'bundles':{}} wrapper, or
    the flat merged dict {asset_id: [...]} that fetch_rolimons_item_details
    actually returns ({**assets, **bundles}). The flat merge loses which ids
    were bundles, so callers pass client.bundle_ids to restore that."""
    if "assets" in details or "bundles" in details:
        raw_assets = details.get("assets", {})
        raw_bundles = details.get("bundles", {})
    else:
        raw_assets = details
        raw_bundles = {k: details[k] for k in {str(i) for i in (bundle_ids or ())} if k in details}
    all_items = {}
    all_items.update(raw_assets)
    all_items.update(raw_bundles)

    rolimons_items = {}
    for item_id_str, item_data in all_items.items():
        item_id = int(item_id_str)
        value = item_data[IDX_VALUE]
        rap = item_data[IDX_RAP]
        is_bundle = item_id_str in raw_bundles

        effective_value = value if value != -1 else rap
        if effective_value is None or effective_value <= 0:
            continue

        rolimons_items[item_id] = {
            "id": item_id,
            "name": item_data[IDX_NAME],
            "acronym": item_data[IDX_ACRONYM],
            "value": effective_value,
            "rap": rap,
            "demand": item_data[IDX_DEMAND],
            "is_valued": (value != -1),
            "is_projected": (item_data[IDX_PROJECTED] == 1),
            "is_bundle": is_bundle,
        }
    return rolimons_items


def scan_inventory(client, user_id, rolimons_items, skipped_ccids,
                   hold_included=None, verbose=False):
    """Source get_user_collectibles (lines 257-342) via the shared paginator.

    A copy is usable when its CCID is not in skipped_ccids (session upgrade +
    hard exclusions). On-hold copies are skipped unless their CCID is in
    hold_included (clock card un-Xed) - the UI X state is the single truth,
    the old include_on_hold / whitelisted_ccids config toggles are gone.

    Returns the eligible inventory list (one entry per usable instance).
    """
    skipped_ccids = set(skipped_ccids or [])
    hold_included = set(hold_included or [])
    asset_counts = {}

    for inst in client.iter_tradable_items(user_id):
        target = inst.get("itemTarget") or {}
        target_id_str = target.get("targetId")
        item_name = inst.get("itemName")

        mapped_asset_id = int(target_id_str) if target_id_str else None
        if not mapped_asset_id:
            if verbose:
                log(f"  Skipping item '{item_name}': Could not find target ID.")
            continue
        if mapped_asset_id not in rolimons_items:
            if verbose:
                log(f"  Skipping item '{item_name}' (ID: {mapped_asset_id}): Not found in Rolimons item data.")
            continue

        # iter_tradable_items yields flattened per-copy instances.
        ccid = inst.get("collectibleItemInstanceId")
        if ccid and ccid in skipped_ccids:
            if verbose:
                log(f"  Skipping item instance (CCID: {ccid}): Excluded this session.")
            continue
        if inst.get("isOnHold", False) and not (ccid and ccid in hold_included):
            if verbose:
                log(f"  Skipping item instance (CCID: {ccid}): On hold.")
            continue

        asset_counts[mapped_asset_id] = asset_counts.get(mapped_asset_id, 0) + 1

    items_found = []
    for asset_id, total in asset_counts.items():
        if verbose:
            log(f"  Item {asset_id} ({rolimons_items[asset_id]['name']}): {total} usable")
        for _ in range(total):
            items_found.append(asset_id)

    return sorted(items_found)


def build_source_pool(legacy_pool, snapshot, catalog_items, *, exclude_bundles=True,
                      bundle_ids=None):
    """Use source-eligible prices only; Rolimons supplies metadata, never prices."""
    bundles = {str(item_id) for item_id in (bundle_ids or ())}
    pool = {}
    for raw_id, price in snapshot.get("prices", {}).items():
        item_id = int(raw_id)
        row = catalog_items.get(str(item_id), {})
        legacy = legacy_pool.get(item_id, {})
        is_bundle = (str(item_id) in bundles or bool(legacy.get("is_bundle"))
                     or row.get("bundleId") == str(item_id))
        if exclude_bundles and is_bundle:
            continue
        is_valued = True
        if snapshot["basis"] == "routility_value":
            try:
                basis_amount(row.get("value"), snapshot["basis"])
            except ValueError:
                is_valued = False
        pool[item_id] = {
            "id": item_id, "name": legacy.get("name") or row.get("name") or f"ID:{item_id}",
            "acronym": preferred_acronym({**legacy, "id": item_id, "is_bundle": is_bundle}, row),
            "value": basis_amount(price, snapshot["basis"]),
            "rap": legacy.get("rap", int(row.get("rap") or 0)),
            "demand": legacy.get("demand", -1), "is_valued": is_valued,
            "is_projected": legacy.get("is_projected", False), "is_bundle": is_bundle,
        }
    return pool


def generate_upgrades(client, ucfg, user_id, excluded_ccids=None, verbose=False,
                      value_overrides=None, generation=None, *,
                      basis="rolimons_value", pricing_snapshot=None,
                      target_aims=None, routility_items=None):
    """Full pipeline: fetch pool -> overrides -> inventory -> drop detection ->
    core search -> named editable results. Returns list of result dicts.
    value_overrides: {str(asset_id): value} from the UI Override column; wins
    over both custom_values.txt entries and raw Rolimons values.
    generation: optional caller-owned dict for this call's metadata
    (itemdetails_fetched_at + per-call drop_detection status), attached to
    every result dict."""
    if generation is None:
        generation = {}
    dd_status = {
        "state": "disabled", "reason": None, "best_prices_fetched_at": None,
        "eligible_count": 0, "checked_count": 0, "missing_best_price_count": 0,
    }
    generation["drop_detection"] = dd_status
    details = client.fetch_rolimons_item_details() or {}
    cache = getattr(client, "_details_cache", None)
    generation["itemdetails_fetched_at"] = cache[0] if cache else None
    if not details and basis == "rolimons_value":
        log("Failed to fetch Rolimons data.")
        if (ucfg.get("drop_detection") or {}).get("enabled", False):
            dd_status["state"] = "failed"
            dd_status["reason"] = ("itemdetails unavailable; "
                                   "drop detection not run")
        return []

    rolimons_items = build_rolimons_pool(
        details, ucfg.get("exclude_bundles", True),
        bundle_ids=getattr(client, "bundle_ids", None))

    if basis != "rolimons_value":
        rolimons_items = build_source_pool(
            rolimons_items, pricing_snapshot or {"basis": basis}, routility_items or {},
            exclude_bundles=ucfg.get("exclude_bundles", True),
            bundle_ids=getattr(client, "bundle_ids", None))

    data_dir = state.data_dir()
    custom_values = load_custom_values(data_dir) if basis == "rolimons_value" else {}
    give_value_sources = {i: "custom_values.txt" for i in custom_values}
    for k in (value_overrides or {}):
        give_value_sources[int(k)] = "ui_override"
    try:
        overrides = {int(k): basis_amount(v, basis)
                     for k, v in (value_overrides or {}).items()}
    except (TypeError, ValueError, ArithmeticError):
        return []
    custom_values = {**custom_values, **overrides}
    target_values = load_target_values(data_dir) if basis == "rolimons_value" else {
        int(item_id): basis_amount(value, basis) for item_id, value in (target_aims or {}).items()
    }

    # session upgrade + hard exclusions both skip copies in the scan (hard set
    # is scan-side ONLY - the sender pool keeps its own separate hard filter)
    skipped_ccids = set(excluded_ccids or []) | state.session_hard_ccids
    inventory = scan_inventory(
        client, user_id, rolimons_items, skipped_ccids,
        hold_included=state.session_upgrade_hold_included, verbose=verbose)
    log(f"Found {len(inventory)} eligible items in inventory.")

    finder = _Finder(ucfg, rolimons_items, inventory,
                     custom_values, target_values, give_value_sources,
                     basis=basis, pricing_snapshot=pricing_snapshot)
    finder.rebuild_sorted_targets()
    detector_config = ucfg.get("drop_detection", {})
    if basis == "routility_usd":
        detector_config = {"enabled": False}
    tiers = None
    if basis == "routility_value":
        tiers = sorted({int(Decimal(str(row["value"]))) for row in (routility_items or {}).values()
                        if row.get("value") is not None
                        and Decimal(str(row["value"])).is_finite()
                        and Decimal(str(row["value"])) == Decimal(str(row["value"])).to_integral_value()})
    finder.apply_drop_detection_to_targets(detector_config, status=dd_status,
                                           value_tiers=tiers)
    # what the filters removed this generation - surfaced by the send-tab export
    client.last_gen_drops = getattr(finder, "last_dd_dropped_names", [])
    client.last_gen_bundles = (
        sorted(v["name"] for v in rolimons_items.values() if v.get("is_bundle"))
        if ucfg.get("exclude_bundles", True) else [])
    finder.find_upgrades()
    results = finder.build_results()
    for r in results:
        r["generation"] = generation
    return results
