"""Limdex's frozen-only implementation of pywebview's module_property API.

The dependency wheel and its source disagree on license terms. PyInstaller
resolves this independent implementation first. The lock stays intact for
the source environment. No other proxy_tools API is required by pywebview.
"""
import sys
from types import ModuleType


def module_property(getter):
    """Expose a zero-argument getter as a lazy, read-only module attribute."""
    owner = sys.modules[getter.__module__]
    if type(owner) is ModuleType:
        # Use a class per decorated module, never the shared ModuleType.
        owner.__class__ = type("LimdexProperties", (ModuleType,), {})
    setattr(type(owner), getter.__name__, property(lambda module: getter()))
    return getter
