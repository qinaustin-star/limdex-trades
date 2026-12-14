"""Check alternate drawings separately from the private bundled icons."""
import hashlib
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from tools.draw_badges import OUTPUT, glyph, main


class DrawingsTest(unittest.TestCase):
    def test_alternate_drawings_are_separate(self):
        self.assertTrue(OUTPUT.is_relative_to(Path(__file__).resolve().parents[1] / "build"))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        web = Path(temp.name) / "webui"
        main(web)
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

    def test_bundled_card_icons(self):
        web = Path(__file__).resolve().parents[1] / "webui"
        for name, digest in {
            "robux_icon.png": "e955b0fe6bfaf67ae456167742fd357467ec2327bcdf8391b30868943b788e22",
            "projected_icon.png": "10694aca5bc9191035354687da4a130250ab14fb8a0a32a2a8011bb4c1792c7d",
        }.items():
            self.assertEqual(hashlib.sha256((web / name).read_bytes()).hexdigest(), digest)
        self.assertEqual((web / "robux_icon.png").read_bytes(),
                         (web / "static" / "robux_icon.png").read_bytes())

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
