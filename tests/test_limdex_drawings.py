"""Prevent stale provider artwork in card and web assets."""
from pathlib import Path
import unittest

from PIL import Image

from tools.draw_badges import glyph


class DrawingsTest(unittest.TestCase):
    def test_all_glyphs_match_the_local_drawings(self):
        web = Path(__file__).resolve().parents[1] / "webui"
        static = web / "static"
        assets = {path: (path.stem, 64) for path in (static / "item-badges").glob("*.png")}
        self.assertEqual(len(assets), 7)
        assets.update({
            static / "routility.png": ("utility", 64),
            static / "robux_icon.png": ("robux", 128),
            web / "robux_icon.png": ("robux", 128),
            web / "projected_icon.png": ("projected", 128),
        })
        for path, (name, size) in assets.items():
            with self.subTest(asset=path), Image.open(path) as actual:
                self.assertEqual(actual.mode, "RGBA")
                self.assertEqual(actual.size, (size, size))
                self.assertEqual(actual.getchannel("A").getextrema(), (0, 255))
                self.assertEqual(actual.tobytes(), glyph(name, size).tobytes())
