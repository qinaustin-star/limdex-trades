
# core package init.
# The rolimons library is copied VERBATIM from Trade Maker\rolimons (byte-identical,
# enforced by tests) and uses absolute self-imports (`from rolimons.models import ...`).
# Make this directory a path root so those absolute imports resolve to core\rolimons
# without modifying the vendored code.
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
