import base64
import hashlib
import importlib.util
import re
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
        for name in NAMES:
            digest = hashlib.sha256((ASSET_DIR / f"{name}.png").read_bytes()).hexdigest()
            self.assertIn(f"| `{name}.png` | `{digest}` |", readme)

    def test_static_directory_is_packaged_by_existing_build_config(self):
        self.assertIn("scripts\\package_app.py", (ROOT / "build.bat").read_text(encoding="utf-8"))
        package = (ROOT / "scripts/package_app.py").read_text(encoding="utf-8")
        self.assertIn("webui/static;webui/static", package)
        self.assertIn("--add-data", package)

    def test_projected_preserves_transparent_exclamation_cutouts(self):
        with Image.open(ASSET_DIR / "projected.png") as image:
            alpha = image.getchannel("A")
            self.assertEqual(alpha.getpixel((32, 34)), 0)
            self.assertEqual(alpha.getpixel((32, 42)), 0)
            self.assertEqual(alpha.getpixel((25, 42)), 255)


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Optional Playwright not installed")
class ItemBadgeBrowserTests(unittest.TestCase):
    def test_queue_badges_and_currency_do_not_inherit_thumbnail_backgrounds(self):
        from playwright.sync_api import sync_playwright

        template = (ROOT / "webui/templates/index.html").read_text(encoding="utf-8")
        css = (ROOT / "webui/static/palette.css").read_text(encoding="utf-8")
        css += "\n" + "\n".join(re.findall(r"<style\b[^>]*>(.*?)</style>", template, re.S))
        renderer = (ROOT / "webui/static/item-badges.js").read_text(encoding="utf-8")

        def image(name):
            return "data:image/png;base64," + base64.b64encode(
                (ASSET_DIR / f"{name}.png").read_bytes()).decode("ascii")

        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=True)
            except Exception as exc:
                raise unittest.SkipTest(f"Optional Chromium unavailable: {exc}")
            try:
                page = browser.new_page()
                page.route("**/*", lambda route: route.abort())
                page.set_content(f'<style>{css}</style><span class="uitem"><img id="thumb" src="{image("rare")}">'
                                 '<span>Fixture item</span><span class="item-badges" id="flags"></span></span>'
                                 f'<span class="uitem"><b><img class="robux-icon" src="{image("robux")}"> 100 R$</b></span>')
                page.add_script_tag(content=renderer)
                page.evaluate("document.querySelector('#flags').innerHTML=ItemBadges.render(['projected','hyped','hoarded','ultra-rare'])")
                page.evaluate("images=>document.querySelectorAll('.item-badge img').forEach(x=>x.src=images[x.parentElement.dataset.badge])",
                              {name: image(name) for name in NAMES})
                page.wait_for_function("[...document.images].every(x=>x.complete && x.naturalWidth>0)")
                for width in (1440, 375):
                    page.set_viewport_size({"width": width, "height": 400})
                    for theme in ("dark", "light"):
                        with self.subTest(width=width, theme=theme):
                            page.evaluate("theme=>document.documentElement.dataset.theme=theme", theme)
                            styles = page.locator('.item-badge img,.robux-icon').evaluate_all(
                                "xs=>xs.map(x=>{const s=getComputedStyle(x);return [s.backgroundColor,s.borderTopWidth]})")
                            self.assertEqual(styles, [["rgba(0, 0, 0, 0)", "0px"]] * 5)
                            self.assertNotEqual(page.locator('#thumb').evaluate(
                                "x=>getComputedStyle(x).backgroundColor"), "rgba(0, 0, 0, 0)")
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
