import unittest

from core.item_badges import badges_for, build_badge_map


class ItemBadgeTests(unittest.TestCase):
    def test_v3_rare_is_not_hyped(self):
        row = ["Rare item", "", 100, 200, 200, 2, 1, -1, 1]
        self.assertEqual(badges_for(row, {}), ("rare",))

    def test_maximum_badges_are_ordered_and_deduplicated(self):
        legacy = ["A", "", 100, 200, 200, 2, 1, 1, 1, 1]
        rt = {"projected": True, "hyped": True, "hoarded": True,
              "rare": True, "ultra": True}
        before = (legacy[:], dict(rt))
        self.assertEqual(badges_for(legacy, rt),
                         ("projected", "hyped", "hoarded", "ultra-rare"))
        self.assertEqual((legacy, rt), before)

    def test_only_explicit_positive_flags_count(self):
        row = ["A", "", 0, 1, 1, 2, 1, True, "1", 1]
        malformed = {"projected": "true", "hyped": 1, "hoarded": {},
                     "rare": False, "ultra": False}
        self.assertEqual(badges_for(row, malformed), ("rare",))

    def test_v3_and_legacy_positions_and_unknown_lengths(self):
        v3 = ["A", "", 0, 1, 1, 2, 1, 1, 1]
        legacy = ["A", "", 0, 1, 1, 2, 1, 1, 1, 1]
        self.assertEqual(badges_for(v3), ("projected", "rare"))
        self.assertEqual(badges_for(legacy), ("projected", "hyped", "rare"))
        self.assertEqual(badges_for(["A", "", 0, 1, 1, 2, 1, 1]), ())

    def test_map_unions_string_numeric_and_bundle_ids_without_losing_provider(self):
        rol = {123: ["A", "", 0, 1, 1, 2, 1, 1, 0], "bundle": ["B"]}
        rt = {"123": {"projected": True}, "456": {"hyped": True}}
        result = build_badge_map(rol, rt)
        self.assertEqual(result, {"123": ["projected"], "bundle": [], "456": ["hyped"]})


if __name__ == "__main__":
    unittest.main()
