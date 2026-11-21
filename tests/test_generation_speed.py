"""Complete pre-optimization results plus runnable work-avoidance checks."""
from collections import Counter
from decimal import Decimal, Overflow, localcontext
from itertools import combinations
import json
from pathlib import Path
import random
import time
import unittest

from finders import combo_finder as cf, upgrade_finder as uf
from tests.test_upgrade_finder import _cfg, _pool


def unpack(value):
    if isinstance(value, dict):
        if set(value) == {"$decimal"}:
            return Decimal(value["$decimal"])
        return {k: unpack(v) for k, v in value.items()}
    if isinstance(value, list):
        return [unpack(v) for v in value]
    return value


def run_case(case):
    if case["kind"] == "combo":
        args = {**case["args"], "targets": {int(k): v for k, v in case["args"]["targets"].items()}}
        return cf.generate_combos(case["items"], **args)
    numeric_keys = lambda d: {int(k): v for k, v in d.items()}
    finder = uf._Finder(case["cfg"], numeric_keys(case["pool"]), case["inventory"],
                        numeric_keys(case["custom"]), numeric_keys(case["target"]),
                        basis=case["basis"], pricing_snapshot=case["snapshot"])
    finder.rebuild_sorted_targets()
    finder.find_upgrades()
    return finder.build_results()


class GenerationSpeedTests(unittest.TestCase):
    def test_complete_ordered_original_results_across_values_usd_and_filters(self):
        cases = unpack(json.loads(Path(__file__).with_name("generation_reference.json").read_text()))
        for i, case in enumerate(cases):
            with self.subTest(case=i, kind=case["kind"]):
                self.assertEqual(run_case(case), case["expected"])

    def test_duplicate_copy_search_never_enumerates_physical_copy_permutations(self):
        pool = {i: {"id": i, "name": f"Synthetic {i}", "acronym": f"S{i}",
                    "value": 1000+i*100, "rap": 900+i*80, "demand": 2,
                    "is_bundle": False, "is_valued": True, "is_projected": False}
                for i in range(1, 601)}
        inventory = [i for i in range(1, 11) for _ in range(10)]
        f = uf._Finder(_cfg(upgrade_targets={"3_items": "5-7%", "4_items": "5-7%"}),
                       pool, inventory, {}, {})
        f.rebuild_sorted_targets()
        started = time.process_time()
        f.find_upgrades()
        elapsed = time.process_time() - started
        self.assertEqual(len(f.build_results()), 44)
        self.assertLess(elapsed, .5, "Duplicate-copy enumeration still dominates this fixed offline case")

    def test_unique_copy_recipes_preserve_first_encounter_and_quantities(self):
        self.assertTrue(hasattr(uf, "_inventory_combinations"), "Distinct-copy enumeration is missing")
        rng = random.Random(517)
        for _ in range(60):
            inventory = [rng.randint(1, 5) for _ in range(rng.randint(3, 13))]
            for ids in (inventory, sorted(inventory)):
                for count in (3, 4):
                    expected = list(dict.fromkeys(tuple(sorted(c)) for c in combinations(ids, count)))
                    self.assertEqual(list(uf._inventory_combinations(ids, count)), expected)
        repeated = [i for i in range(1, 11) for _ in range(10)]
        self.assertEqual(sum(1 for _ in uf._inventory_combinations(repeated, 3)), 220)
        self.assertEqual(sum(1 for _ in uf._inventory_combinations(repeated, 4)), 715)

    def test_large_exact_usd_impossible_sum_is_rejected_without_pair_explosion(self):
        items = [{"id": i+1, "name": f"S{i}", "value_typed": Decimal(1000+2*i)/100}
                 for i in range(1420)]
        started = time.process_time()
        self.assertEqual(cf.generate_combos(items, {4: Decimal("50.01")}), [])
        self.assertLess(time.process_time()-started, .5,
                        "Exact impossible USD sums still build a million unnecessary pairs")

    def test_float_and_rounding_sensitive_decimal_inputs_keep_original_matches(self):
        # Only assert IDs/order here; the complete result fixtures cover names/metadata.
        for values, expected in (
                ([.1, .2, .3], [[1, 2, 2, 3], [2, 2, 2, 2]]),
                ([Decimal("1.234"), Decimal("2.345"), Decimal("3.456")],
                 [[1, 1, 3, 3], [1, 2, 2, 3], [2, 2, 2, 2]])):
            with localcontext() as ctx:
                ctx.prec = 4
                items = [{"id": i+1, "name": f"S{i}", "value_typed": v}
                         for i, v in enumerate(values)]
                target = sum([values[0], values[1], values[1], values[2]])
                self.assertEqual([r["item_ids"] for r in cf.generate_combos(items, {4: target})],
                                 expected)

    def test_mixed_integer_decimal_values_keep_context_overflow_behavior(self):
        items = [{"id": 1, "name": "A", "value_typed": Decimal(1)},
                 {"id": 2, "name": "B", "value_typed": 1000}]
        with localcontext() as ctx:
            ctx.Emax = 2
            with self.assertRaises(Overflow):
                cf.generate_combos(items, {2: 2000})
            ctx.traps[Overflow] = False
            result = cf.generate_combos(items, {3: 2000})
            self.assertEqual(len(result), 1)
