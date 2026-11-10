import unittest
from copy import deepcopy
from decimal import Decimal

from core.pricing import (
    make_snapshot, money, normalize_basis_inputs, robux_amount, side_estimate, wire,
)


class PricingTests(unittest.TestCase):
    def test_bulk_usd_eligibility_is_explicit_and_value_independent(self):
        from core.pricing import usd_eligible
        self.assertTrue(usd_eligible({"priceBasis": "usd", "usd": Decimal("7.80"), "value": None}))
        for basis in ("rap", None, "", "USD", " usd ", True, {}, []):
            self.assertFalse(usd_eligible({"priceBasis": basis, "usd": Decimal("7.80")}))
        for amount in (None, True, "", "NaN", "Infinity", "-1", "0"):
            self.assertFalse(usd_eligible({"priceBasis": "usd", "usd": amount}))

    def usd_snapshot(self, prices=None, rate="3", enabled=True):
        return {
            "basis": "routility_usd", "unit": "usd",
            "prices": prices or {"1": Decimal("7.80")}, "catalog_at": 1,
            "conversion": {"enabled": enabled, "usd_per_1000": rate},
            "created_at": 3,
        }

    def test_conversion_does_not_change_item_prices(self):
        snapshot = self.usd_snapshot()
        self.assertEqual(robux_amount(1, snapshot), Decimal("0.003"))
        self.assertEqual(side_estimate({"1": 1}, 100, snapshot)["amount"], "8.100")
        self.assertEqual(snapshot["prices"]["1"], Decimal("7.80"))

    def test_missing_price_makes_full_total_unavailable(self):
        result = side_estimate({"1": 1, "2": 1}, 0, self.usd_snapshot())
        self.assertFalse(result["complete"])
        self.assertIsNone(result["amount"])
        self.assertEqual(result["missing_ids"], ["2"])

    def test_disabled_conversion_only_rejects_nonzero_robux(self):
        snapshot = self.usd_snapshot(enabled=False)
        self.assertEqual(side_estimate({}, 0, snapshot)["amount"], "0")
        self.assertTrue(side_estimate({}, 1, snapshot)["robux_unpriced"])

    def test_usd_eligibility_uses_bulk_classification_independent_of_value(self):
        catalog = {"items": {
            "1": {"priceBasis": "usd", "value": None, "usd": Decimal("2.50")},
            "2": {"priceBasis": "rap", "value": Decimal("200"), "usd": Decimal("9.00")},
            "3": {"priceBasis": "usd", "value": Decimal("300"), "usd": None},
            "4": {"value": Decimal("400"), "usd": Decimal("4.00")},
        }, "fetched_at": 10, "revision": 4}
        usd = make_snapshot("routility_usd", {}, catalog,
                            {"enabled": True, "usd_per_1000": "3"}, now=11)
        rv = make_snapshot("routility_value", {}, catalog, {}, now=11)
        self.assertEqual(usd["prices"], {"1": Decimal("2.50")})
        self.assertEqual(set(rv["prices"]), {"2", "3", "4"})
        self.assertEqual(usd["classification_source"], "routility_public_items.priceBasis")
        self.assertEqual(usd["catalog_revision"], 4)
        before = deepcopy(usd)
        refreshed = {"items": {**catalog["items"],
                               "1": {**catalog["items"]["1"], "priceBasis": "rap"},
                               "2": {**catalog["items"]["2"], "priceBasis": "usd"}},
                     "fetched_at": 12, "revision": 5}
        new_usd = make_snapshot("routility_usd", {}, refreshed,
                                {"enabled": True, "usd_per_1000": "3"}, now=13)
        self.assertEqual(new_usd["prices"], {"2": Decimal("9.00")})
        self.assertEqual(usd, before)

    def test_legacy_values_hydrate_only_rolimons_and_helpers_copy_inputs(self):
        cfg = {"finders": {"upgrade": {"max_target_value": 60000}},
               "pricing": {"basis_inputs": {}}}
        normalized = normalize_basis_inputs(cfg, "routility_usd")
        self.assertIsNone(normalized["upgrade"].get("max_target_value"))
        self.assertEqual(normalize_basis_inputs(cfg, "rolimons_value")["upgrade"]["max_target_value"], 60000)
        self.assertIsNot(normalized["overrides"], normalize_basis_inputs(cfg, "routility_usd")["overrides"])

    def test_money_validation_and_wire_precision(self):
        for bad in (True, None, "", "NaN", "Infinity", "-1", "0"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                money(bad)
        self.assertEqual(wire({"amount": Decimal("0.003"), "count": 2}),
                         {"amount": "0.003", "count": 2})


if __name__ == "__main__":
    unittest.main()
