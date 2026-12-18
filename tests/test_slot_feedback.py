"""The custom trade picker uses accessible slots and owned hold data."""
from pathlib import Path
import re
import unittest

HTML = Path(__file__).resolve().parents[1] / 'webui/templates/index.html'

class SlotFeedbackTests(unittest.TestCase):
    def test_slots_and_held_counts(self):
        html = HTML.read_text(encoding='utf-8')
        self.assertIn('customHeldCount', html)
        self.assertIn('slot-remove', html)
        start = html.index('function customSlotHTML(')
        body = html[start:html.index('\n}', start)]
        self.assertIn('tabindex="0"', body)
        self.assertIn('onkeydown=', body)

    def test_empty_plus_hidden_until_hover_or_focus(self):
        html = HTML.read_text(encoding='utf-8')
        css = "\n".join(re.findall(r"<style\b[^>]*>(.*?)</style>", html, re.S))
        self.assertIn('#customModal .slot.empty .pp', css)
        self.assertIn('#customModal .slot.empty:hover .pp', css)
        self.assertIn('#customModal .slot.empty:focus-visible .pp', css)
        self.assertIn('class="pp"', html)
