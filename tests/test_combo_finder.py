r'''Tests for finders.combo_finder (typed-value rework, plan todo 5).'''

import unittest
from decimal import Decimal

from finders.combo_finder import generate_combos


def item(iid, name, value, acronym=None, **kw):
    d = {"id": iid, "name": name, "acronym": acronym, "value_typed": value}
    d.update(kw)
    return d


class TestGenerateCombos(unittest.TestCase):
    def setUp(self):
        # Values chosen so exact sums exist: 10+20=30, 10+10+10=30, 5+5+20=30
        self.items = [
            item(1, "Alpha", 10, "ALP"),
            item(2, "Beta", 20, "BET"),
            item(3, "Gamma", 5, "GAM"),
            item(4, "Delta", 15, "DEL"),
        ]

    def test_exact_sum_matches_all_sizes_at_once(self):
        out = generate_combos(self.items, {2: 30, 3: 30, 4: 40})
        sizes = sorted(r["size"] for r in out)
        self.assertIn(2, sizes)
        self.assertIn(3, sizes)
        twos = [r for r in out if r["size"] == 2]
        self.assertEqual(sorted(twos[0]["item_ids"]), [1, 2])

    def test_blank_target_size_generates_nothing(self):
        out = generate_combos(self.items, {2: 30, 3: None, 4: None})
        self.assertTrue(out)
        self.assertTrue(all(r["size"] == 2 for r in out))

    def test_decimal_combo_is_exact(self):
        items = [item(1, "A", Decimal("0.10")), item(2, "B", Decimal("0.20"))]
        self.assertEqual([r["item_ids"] for r in generate_combos(
            items, {2: Decimal("0.30")})], [[1, 2]])
        self.assertEqual(generate_combos(items, {2: Decimal("0.3001")}), [])

    def test_blank_item_values_excluded_entirely(self):
        items = [item(1, "Alpha", 10), item(9, "NoValue", None)]
        out = generate_combos(items, {2: 20})
        for r in out:
            self.assertNotIn(9, r["item_ids"])

    def test_blacklist_excludes_id(self):
        out = generate_combos(self.items, {2: 30}, blacklisted_ids=[1])
        for r in out:
            self.assertNotIn(1, r["item_ids"])

    def test_whitelist_overrides_blacklist(self):
        out = generate_combos(self.items, {2: 30},
                              blacklisted_ids=[1], whitelisted_ids=[1, 2])
        self.assertTrue(any(sorted(r["item_ids"]) == [1, 2] for r in out))

    def test_max_item_value_filter(self):
        out = generate_combos(self.items, {2: 30}, max_item_value=15)
        for r in out:
            self.assertNotIn(2, r["item_ids"])  # Beta=20 > 15

    def test_exclude_bundles(self):
        items = self.items + [item(5, "BundleThing", 10, is_bundle=True)]
        out = generate_combos(items, {2: 20}, exclude_bundles=True)
        for r in out:
            self.assertNotIn(5, r["item_ids"])

    def test_base_is_highest_value_member_not_combo_piece(self):
        # 3-item combo 5+5+20: base must be Beta (20), never Gamma.
        out = generate_combos(self.items, {3: 30})
        threes = [r for r in out if r["size"] == 3 and r["item_ids"] == [2, 3, 3]]
        self.assertEqual(len(threes), 1)
        self.assertEqual(threes[0]["base_id"], 2)
        self.assertTrue(threes[0]["group_name"].startswith("DownBET"))

    def test_ranks_increment_per_base(self):
        out = generate_combos(self.items, {2: 30, 3: 30})
        by_base = {}
        for r in out:
            by_base.setdefault(r["base_id"], []).append(r["group_name"])
        for names in by_base.values():
            nums = sorted(int(n.rsplit(chr(0x44) + "", 1)[-1:]) if False else int("".join(ch for ch in n if ch.isdigit()))
                          for n in names)
            self.assertEqual(nums, list(range(1, len(nums) + 1)))

    def test_no_active_targets_returns_empty(self):
        self.assertEqual(generate_combos(self.items, {2: None, 3: None, 4: None}), [])

    def test_empty_items_returns_empty(self):
        self.assertEqual(generate_combos([], {2: 30}), [])


if __name__ == "__main__":
    unittest.main()
