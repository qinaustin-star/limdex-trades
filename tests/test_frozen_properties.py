"""Ensure frozen webview properties remain lazy and local to each module."""
from types import ModuleType
import sys
import unittest
from unittest.mock import patch

from tools.frozen.proxy_tools import module_property


class ModuleProperties(unittest.TestCase):
    def test_lazy_dynamic_and_scoped(self):
        owners = {name: ModuleType(name) for name in ("first", "second")}
        with patch.dict(sys.modules, owners):
            for name, module in owners.items():
                module.module_property = module_property
                exec("@module_property\ndef value(): return current", vars(module))
                module.current = name
            self.assertEqual(owners["first"].value, "first")
            self.assertEqual(owners["second"].value, "second")
            owners["first"].current = "updated"
            self.assertEqual(owners["first"].value, "updated")
            with self.assertRaises(AttributeError):
                owners["first"].value = "overwritten"
