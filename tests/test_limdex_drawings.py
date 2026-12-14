"""Check generated item artwork and preserve the two original provider icons."""
import hashlib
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

    def test_original_provider_icons(self):
        static = Path(__file__).resolve().parents[1] / "webui" / "static"
        for name, digest in {
            "rolimons.svg": "58e5a07a71d75a169568a74a0b79199fe5baa7fed611fcdeda83a3121e2900ea",
            "routility.png": "ca9bcecb08ab5a7670ae09623808e7b8689b1fd7a4a429bc95912f2a824fe1fe",
        }.items():
            with self.subTest(name=name):
                data = (static / name).read_bytes()
                if name.endswith(".svg"):
                    data = data.replace(b"\r\n", b"\n")
                self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
