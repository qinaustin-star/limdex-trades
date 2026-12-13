"""Image-cache path and thumbnail-fallback regressions.

Two separate defects lived here:

1. webui/server.py opened data/item_images_cache.json for the users preview,
   but the cache is written to data/item caches/item_images_cache.json by
   gate/ccid_gate.py. Nothing ever creates the file the preview read, so it
   silently came up empty and the preview showed no item images at all.

2. The custom-trade slot images had no failure handler. A Roblox thumbnail url
   that has expired returns 403 and rendered as a broken-image box. The item
   grids avoid this by keeping the <img> display:none until onload fires; the
   slots did not.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "webui", "templates", "index.html")
SERVER = os.path.join(HERE, "..", "webui", "server.py")
NODE = shutil.which("node")


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class CachePathTest(unittest.TestCase):
    def test_preview_uses_the_real_cache_file(self):
        src = _read(SERVER)
        self.assertNotIn(
            'state.store_path("item_images_cache.json")', src,
            "the users preview still reads a path nothing writes")
        self.assertIn(
            "ccid_gate.load_images_cache", src,
            "the preview should resolve the cache via ccid_gate's loader")

    def test_declared_cache_path(self):
        from gate import ccid_gate
        self.assertEqual(
            os.path.join("item caches", "item_images_cache.json"),
            ccid_gate._IMAGES_CACHE_FILE)


class ThumbnailFallbackTest(unittest.TestCase):
    def setUp(self):
        self.t = _read(TEMPLATE)

    def test_custom_slot_image_has_a_failure_handler(self):
        body = self.t[self.t.index("function customSlotHTML("):]
        body = body[:body.index("\n}")]
        self.assertIn("imgfail", body,
                      "the trade slot image has no onerror, so a dead url "
                      "renders as a broken-image box")

    def test_imgfail_style_exists(self):
        self.assertIn("#customModal .slot-art > img.imgfail", self.t)
        self.assertIn(":has(img.imgfail)", self.t)

    def test_item_grids_still_hide_images_until_onload(self):
        """The graceful path the slots were missing."""
        self.assertRegex(self.t, r"\.cimg img[^{]*\{[^}]*display:\s*none")
        self.assertIn(".cimg img.on", self.t)


@unittest.skipUnless(NODE, "node is required to syntax-check the inline script")
class InlineScriptTest(unittest.TestCase):
    def test_inline_script_parses(self):
        script = re.search(r"<script>(.*?)</script>", _read(TEMPLATE), re.S).group(1)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                         encoding="utf-8") as fh:
            fh.write(script)
            path = fh.name
        self.addCleanup(os.unlink, path)
        out = subprocess.run([NODE, "--check", path], capture_output=True, text=True)
        self.assertEqual(0, out.returncode, out.stderr)


if __name__ == "__main__":
    unittest.main()
