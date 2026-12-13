import io
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops

from core import trade_card


class ItemBadgeCardTests(unittest.TestCase):
    def test_badge_boxes_wrap_with_padding_and_separation(self):
        boxes = trade_card._badge_boxes(4, width=120)
        self.assertEqual(boxes, [(6, 6, 30, 30), (36, 6, 60, 30),
                                 (66, 6, 90, 30), (6, 36, 30, 60)])
        self.assertEqual(trade_card._badge_rail_height(4, width=120), 66)
        self.assertEqual(trade_card._badge_rail_height(0, width=120), 0)
        self.assertTrue(all(x1 >= 6 and y1 >= 6 and x2 <= 114 and y2 <= 114
                            for x1, y1, x2, y2 in boxes))
        self.assertTrue(all(a[2] + 6 <= b[0] or b[2] + 6 <= a[0]
                            or a[3] + 6 <= b[1] or b[3] + 6 <= a[1]
                            for i, a in enumerate(boxes) for b in boxes[i + 1:]))

    def test_unsupported_badge_names_never_form_a_path(self):
        with self.assertRaises(ValueError):
            trade_card._badge_img("../projected")

    def test_card_reserves_side_local_rails_above_totals(self):
        art = Image.new("RGBA", (40, 40), (180, 20, 20, 255))
        item = {"id": 11, "name": "Long item", "value": 500, "rap": 400,
                "is_tag": False, "badges": ["projected", "hyped", "hoarded", "ultra-rare"]}
        trade = {"player_id": 0, "player_name": "A very long player name",
                 "offer_items": [dict(item) for _ in range(4)],
                 "request_items": [dict(item) for _ in range(4)],
                 "offer_value": 2000, "request_value": 2000,
                 "offer_rap": 1600, "request_rap": 1600,
                 "offer_robux": 123, "request_robux": 456,
                 "pricing": {"usd_available": True, "display_unit": "value",
                             "offer_usd": "1.25", "request_usd": "2.50"}}
        with patch.object(trade_card, "_img_for", return_value=art):
            image = Image.open(io.BytesIO(trade_card.render_trade_card(
                trade, header=False))).convert("RGB")
        # No-header legacy layout is 270px with both Robux rows and USD addon;
        # the shared maximum badge rail adds exactly 66px.
        self.assertEqual(image.size, (1096, 336))
        bg = Image.new("RGB", image.size, (28, 30, 38))
        self.assertIsNotNone(ImageChops.difference(image, bg).getbbox())
        for x in (24, 574):
            region = image.crop((x, 172, x + 100, 238))
            self.assertIsNotNone(ImageChops.difference(
                region, Image.new("RGB", region.size, (28, 30, 38))).getbbox())

    def test_tags_do_not_receive_badges_and_explicit_empty_beats_legacy(self):
        art = Image.new("RGBA", (40, 40), (180, 20, 20, 255))
        item = {"id": 11, "name": "Plain", "value": 1, "rap": 1, "is_tag": False,
                "badges": [], "is_projected": True}
        tag = {"id": 0, "name": "Wishlist", "value": 0, "rap": 0, "is_tag": True,
               "badges": ["projected"]}
        seen = []
        with patch.object(trade_card, "_img_for", return_value=art), \
                patch.object(trade_card, "_tag_img", return_value=art), \
                patch.object(trade_card, "_badge_img", side_effect=lambda name: seen.append(name) or art):
            png = trade_card.render_trade_card({
                "player_id": 0, "player_name": "", "offer_items": [dict(item)],
                "request_items": [tag], "offer_value": 1, "request_value": 0,
                "offer_rap": 1, "request_rap": 0}, header=False)
        self.assertEqual(seen, [])
        self.assertEqual(Image.open(io.BytesIO(png)).height, 230)


if __name__ == "__main__":
    unittest.main()
