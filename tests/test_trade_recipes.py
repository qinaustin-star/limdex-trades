import itertools
import unittest

from core.trade_recipes import recipe_key, source_of, source_name, visible_entries


class TradeRecipeTests(unittest.TestCase):
    def trade(self, source="routility_usd", give=None):
        return {"path": "upgrade", "group_name": "UpSTF1",
                "payload": {"give_ids": give or [1, 1], "get_id": 2, "robux_added": 3},
                "generation": {"basis": source, "unit": "usd"}}

    def test_recipe_identity_ignores_display_order_and_source(self):
        one = self.trade("rolimons_value", [1, 1, 3])
        two = self.trade("routility_usd", [3, 1, 1])
        self.assertEqual(recipe_key(one), recipe_key(two))
        self.assertNotEqual(recipe_key(one), recipe_key(self.trade(give=[1, 3])))
        changed = self.trade(give=[1, 1, 3])
        changed["payload"]["robux_added"] = 4
        self.assertNotEqual(recipe_key(one), recipe_key(changed))

    def test_source_precedence_is_deterministic_and_reveals_fallback(self):
        rows = [self.trade(s) for s in ("routility_usd", "custom", "routility_value",
                                         "rolimons_value")]
        for order in itertools.permutations(rows):
            visible = visible_entries(list(order))
            self.assertEqual(len(visible), 1)
            self.assertEqual(source_of(visible[0]), "rolimons_value")
        without_roli = visible_entries(rows[:-1])
        self.assertEqual(source_of(without_roli[0]), "routility_value")

    def test_source_names_preserve_trade_group(self):
        from core.naming import parse_trade_group
        for old in ("DownSTF2", "UpSTF2", "upg1", "123"):
            tagged = source_name(old, "routility_usd", 7)
            self.assertEqual(parse_trade_group(tagged), parse_trade_group(old))


if __name__ == "__main__":
    unittest.main()
