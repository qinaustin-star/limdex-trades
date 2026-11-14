"""Pure exact-decimal pricing helpers shared by generators and previews."""

from copy import deepcopy
from decimal import Decimal, InvalidOperation


BASES = ("rolimons_value", "routility_value", "routility_usd")


def money(raw, *, allow_zero=False):
    if isinstance(raw, bool) or raw is None or raw == "":
        raise ValueError("money must be a finite decimal")
    try:
        amount = raw if isinstance(raw, Decimal) else Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise ValueError("money must be a finite decimal") from None
    if not amount.is_finite() or amount < 0 or (amount == 0 and not allow_zero):
        raise ValueError("money must be positive and finite")
    return amount


def usd_available(row):
    if not isinstance(row, dict):
        return False
    try:
        money(row.get("usd"))
        return True
    except ValueError:
        return False


def normalize_usd_options(raw=None):
    raw = {} if raw is None else raw
    keys = {"include_valued", "include_unvalued"}
    if not isinstance(raw, dict) or set(raw) - keys:
        raise ValueError("invalid USD options")
    if any(type(value) is not bool for value in raw.values()):
        raise ValueError("USD options must be booleans")
    return {key: raw.get(key, False) for key in sorted(keys)}


def usd_eligible(row, options=None):
    options = normalize_usd_options(options)
    if not usd_available(row):
        return False
    classification = row.get("priceBasis")
    if classification == "usd":
        return True
    if classification != "rap":
        return False
    try:
        money(row.get("value"))
        valued = True
    except ValueError:
        valued = False
    return options["include_valued" if valued else "include_unvalued"]


def basis_amount(raw, basis):
    """Exact USD amounts; point inputs must be integral, never truncated."""
    amount = money(raw)
    if basis == "routility_usd":
        return amount
    if amount != amount.to_integral_value():
        raise ValueError("point values must be integers")
    return int(amount)


def normalize_basis_inputs(cfg, basis):
    if basis not in BASES:
        raise ValueError("unknown pricing basis")
    pricing = cfg.get("pricing", {}) if isinstance(cfg, dict) else {}
    saved = pricing.get("basis_inputs", {}).get(basis, {})
    defaults = {
        "overrides": {}, "combo_targets": {}, "combo_targets_by_item": {},
        "selected": [], "combo_max_item_value": None, "upgrade": {},
        "ran_upgrades": False,
    }
    if basis == "routility_usd":
        defaults["usd_options"] = normalize_usd_options(
            pricing.get("basis_inputs", {}).get(basis, {}).get("usd_options"))
    if basis == "rolimons_value":
        upgrade_cfg = cfg.get("finders", {}).get("upgrade", {})
        defaults["upgrade"] = deepcopy(upgrade_cfg)
    result = deepcopy(defaults)
    if isinstance(saved, dict):
        for key in result:
            if key in saved:
                result[key] = deepcopy(saved[key])
    if isinstance(saved, dict) and "max_target_value" in saved and "max_target_value" not in saved.get("upgrade", {}):
        result["upgrade"]["max_target_value"] = saved["max_target_value"]
    result["upgrade"].setdefault("max_target_value", None)
    return result


def _price_map(basis, rolimons_pool, catalog, usd_options=None):
    if basis == "rolimons_value":
        result = {}
        for item_id, value in (rolimons_pool or {}).items():
            try:
                amount = money(value)
                if amount == amount.to_integral_value():
                    result[str(item_id)] = amount
            except ValueError:
                continue
        return result
    items = (catalog or {}).get("items", {})
    if basis == "routility_value":
        field = "value"
        eligible = items
    elif basis == "routility_usd":
        field = "usd"
        eligible = {
            item_id: row for item_id, row in items.items()
            if usd_eligible(row, usd_options)
        }
    else:
        raise ValueError("unknown pricing basis")
    result = {}
    for item_id, row in eligible.items():
        try:
            try:
                amount = money(row.get(field))
            except ValueError:
                if basis != "routility_value":
                    raise
                amount = money(row.get("rap"))
            if basis == "routility_value" and amount != amount.to_integral_value():
                continue
            result[str(item_id)] = amount
        except (ValueError, AttributeError):
            continue
    return result


def make_snapshot(basis, rolimons_pool, catalog, conversion, *, now,
                  usd_options=None):
    snapshot = {
        "basis": basis,
        "unit": "usd" if basis == "routility_usd" else "value",
        "prices": _price_map(basis, rolimons_pool, catalog, usd_options),
        "classification_source": ("routility_public_items.priceBasis"
                                   if basis == "routility_usd" else None),
        "catalog_revision": (catalog or {}).get("revision"),
        "catalog_at": (catalog or {}).get("fetched_at"),
        "conversion": deepcopy(conversion or {}),
        "created_at": now,
    }
    if basis == "routility_usd":
        snapshot["usd_options"] = normalize_usd_options(usd_options)
    return snapshot


def robux_amount(amount, snapshot):
    if type(amount) is not int or amount < 0:
        raise ValueError("actual Robux must be a nonnegative integer")
    if snapshot.get("unit") != "usd":
        return Decimal(amount)
    conversion = snapshot.get("conversion", {})
    if not conversion.get("enabled"):
        if amount:
            raise ValueError("Robux conversion is disabled")
        return Decimal(0)
    rate = money(conversion.get("usd_per_1000"))
    return Decimal(amount) * (rate / Decimal(1000))


def side_estimate(counts, actual_robux, snapshot):
    if type(actual_robux) is not int or actual_robux < 0:
        raise ValueError("actual Robux must be a nonnegative integer")
    missing = []
    total = Decimal(0)
    for item_id, quantity in counts.items():
        if type(quantity) is not int or quantity < 1:
            raise ValueError("item quantities must be positive integers")
        price = snapshot.get("prices", {}).get(str(item_id))
        if price is None:
            missing.append(str(item_id))
        else:
            total += money(price, allow_zero=True) * quantity
    robux_unpriced = False
    try:
        total += robux_amount(actual_robux, snapshot)
    except ValueError:
        robux_unpriced = True
    complete = not missing and not robux_unpriced
    return {
        "amount": format(total, "f") if complete else None,
        "complete": complete,
        "missing_ids": sorted(missing),
        "robux_unpriced": robux_unpriced,
    }


def wire(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return {key: wire(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        if isinstance(value, (set, frozenset)):
            value = sorted(value)
        return [wire(item) for item in value]
    return value
