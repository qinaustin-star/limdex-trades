"""CSS regression guard for the beta stylesheet rewrite.

The same wholesale rewrite that damaged the Rolimons beta dropped 100 of 237
selectors here: the stepper (.step-tab and its .step-dot states), every modal
(.modal .field, .modal-back.open .modal), the log and trade rows, and - worst -
.badge-hold, .cbadge.hold, .card.allheld, .card.excluded .ckmark and
tr.row-excluded td, which are the held/excluded marks the Exposure Record
design exists to express. :focus-visible went with them.

None of it raised an error and the suite passed, so the only defence is a
mechanical check. The baseline is the current fully-restored selector set: a
superset of the b1f6ddb stylesheet plus the intentional redesign.
"""

import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "webui", "templates", "index.html")
BASELINE = os.path.join(HERE, "css_baseline.txt")

# Selector -> why it is intentionally gone. A removal with no reason here is a
# bug, not a decision. Currently empty: every baseline selector is live.
ALLOWED_REMOVED = {}


def _style_block():
    with open(TEMPLATE, encoding="utf-8") as fh:
        html = fh.read()
    return html[html.index("<style>") + len("<style>"):html.index("</style>")]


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
        """A restored rule using a token nobody defines dies silently."""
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
