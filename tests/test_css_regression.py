"""CSS regression guard.

A stylesheet is not just decoration here: the page's panels are shown and
hidden BY CSS. So when an edit quietly drops a rule, nothing raises an error
and the test suite stays green - the app just stops working in ways that are
easy to miss. That is not hypothetical: a rewrite of the beta stylesheets
deleted 120 of 197 rules on one app and 100 of 237 on the other, including
the rules that hide all but the selected sub-tab. Every panel rendered on
top of every other one, and it was only caught by opening the app.

This guard freezes the current selector set and fails the suite if an edit
removes one. A removal that is genuinely intended goes in ALLOWED_REMOVED
with a reason, so "I deleted this on purpose" and "I lost this by accident"
cannot look the same.

The second test catches the quieter version of the same fault: a rule that
uses a CSS custom property nobody defines does not error, it just quietly
stops applying.
"""

import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "webui", "templates", "index.html")
BASELINE = os.path.join(HERE, "css_baseline.txt")

# Selector -> why it is intentionally gone. A removal with no reason here is a
# bug, not a decision.
ALLOWED_REMOVED = {
    ".uitem img": "Use .uitem > img for thumbnails only; descendant badge/currency images must not inherit a background or border.",
    "#customModal .slot img": "Limit thumbnail sizing to the clipped slot-art frame so status/badge art keeps its own dimensions.",
    "#customModal .slot img.imgfail": "Thumbnail failure styling is scoped to the slot-art frame; badge images are not thumbnails.",
    ".btn-primary:hover:not(:disabled)": "buttons.css shares one enabled-action hover rule across primary, ok, danger and warn buttons.",
    ".steps::-webkit-scrollbar": "scrollbars.css now styles the step strip with the same global native-scrollbar rule as other scrollable regions.",
    **{f"{scope}::-webkit-scrollbar{part}": "scrollbars.css applies the same native-scrollbar rules globally instead of per panel."
       for scope in ("#reviewList", ".logbox", ".modal")
       for part in ("", "-thumb", "-thumb:hover", "-track")},
}


def _style_block():
    with open(TEMPLATE, encoding="utf-8") as fh:
        html = fh.read()
    styles = re.findall(r"<style\b[^>]*>(.*?)</style>", html, re.S)
    # Include the stylesheets the real template loads, not every file on disk.
    for link in re.findall(r"<link\b[^>]*>", html):
        if not re.search(r"rel=['\"]stylesheet['\"]", link):
            continue
        match = re.search(r"filename=['\"]([^'\"]+\.css)['\"]", link)
        if match:
            with open(os.path.join(HERE, "..", "webui", "static", match[1]), encoding="utf-8") as fh:
                styles.append(fh.read())
    return "\n".join(styles)


def _selectors(css):
    """Every selector in the sheet, ignoring comments and @keyframes bodies."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(
        r"@(?:-webkit-)?keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css, flags=re.S
    )
    found = set()
    for match in re.finditer(r"([^{}]+)\{", css):
        head = match.group(1).strip()
        if not head or head.startswith("@") or "<" in head or ">" in head:
            continue
        for part in head.split(","):
            part = " ".join(part.split())
            if part and not part.startswith("@") and "<" not in part:
                found.add(part)
    return found


def _expected():
    with open(BASELINE, encoding="utf-8") as fh:
        return {line.strip() for line in fh if line.strip()}


class CssRegressionTest(unittest.TestCase):
    def test_consolidated_styles_preserve_replacement_rules(self):
        css = _style_block()
        for selector in ("*::-webkit-scrollbar", "*::-webkit-scrollbar-thumb",
                         ".btn:is(.btn-primary,.btn-ok,.btn-danger,.btn-warn):hover:not(:disabled)"):
            self.assertIn(selector, css)

    def test_no_baseline_selector_dropped(self):
        missing = sorted(_expected() - _selectors(_style_block()))
        allowed = [s for s in missing if s in ALLOWED_REMOVED]
        broken = [s for s in missing if s not in ALLOWED_REMOVED]
        self.assertEqual([], broken, "CSS selectors dropped from the stylesheet")
        self.assertEqual(
            [], [s for s in allowed if not ALLOWED_REMOVED[s]],
            "ALLOWED_REMOVED entries need a non-empty reason",
        )

    def test_no_var_references_undefined_token(self):
        """A rule using a token nobody defines dies without any error."""
        css = _style_block()
        defined = set(re.findall(r"(--[\w-]+)\s*:", css))
        used = set(re.findall(r"var\(\s*(--[\w-]+)\s*(?=[,)])", css))
        undeclared = sorted(
            v for v in used - defined
            if not re.search(r"var\(\s*%s\s*," % re.escape(v), css)
        )
        self.assertEqual([], undeclared, "var() references an undefined token")


if __name__ == "__main__":
    unittest.main()
