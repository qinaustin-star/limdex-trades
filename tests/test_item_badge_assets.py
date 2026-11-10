import unittest
from pathlib import Path

from PIL import Image, ImageChops


ROOT = Path(__file__).resolve().parents[1]
ASSET_DIR = ROOT / "webui" / "static" / "item-badges"
NAMES = ("projected", "hyped", "hoarded", "rare", "ultra-rare", "hold", "robux")


class ItemBadgeAssetsTests(unittest.TestCase):
    def test_assets_are_padded_rgba_pngs_and_documented(self):
        for name in NAMES:
            with self.subTest(name=name), Image.open(ASSET_DIR / f"{name}.png") as image:
                self.assertEqual((image.mode, image.size), ("RGBA", (64, 64)))
                alpha = image.getchannel("A")
                self.assertIsNotNone(alpha.getbbox())
                for edge in (alpha.crop((0, 0, 64, 1)), alpha.crop((0, 63, 64, 64)),
                             alpha.crop((0, 0, 1, 64)), alpha.crop((63, 0, 64, 64))):
                    self.assertIsNone(edge.getbbox())
        with Image.open(ASSET_DIR / "rare.png") as rare, \
                Image.open(ASSET_DIR / "ultra-rare.png") as ultra:
            self.assertEqual(ImageChops.difference(
                rare.getchannel("A").point(lambda p: 255 if p == 255 else 0),
                ultra.getchannel("A").point(lambda p: 255 if p == 255 else 0)
            ).getbbox(), None)
            self.assertNotEqual(rare.convert("RGB").tobytes(), ultra.convert("RGB").tobytes())
        readme = (ASSET_DIR / "README.md").read_text(encoding="utf-8")
        for evidence in ("https://routility.io/", "2026-11-09", "permission",
                         "SHA-256", "transformation", "personal project", "#f6c945"):
            self.assertIn(evidence, readme)

    def test_static_directory_is_packaged_by_existing_build_config(self):
        self.assertIn("webui\\static", (ROOT / "build.bat").read_text(encoding="utf-8"))
        self.assertIn("static", (ROOT / "UnifiedApp.spec").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
