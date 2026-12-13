"""Only image-only item slots retain hover identities in the trade wizard."""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

HTML = (Path(__file__).resolve().parents[1] / 'webui/templates/index.html').read_text(encoding='utf-8')


class Tags(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class HoverCleanupTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required')
    def test_log_rows_do_not_override_accessible_trade_details(self):
        row = re.search(r'return (`<div class="trow".*?</div>`);', HTML, re.S).group(1)
        script = '''
const esc=String, ST_LABEL={failed:'Failed'};
const t={log_line:7,status:'failed',name:'Test Hat',desc:'Offering 2 items',detail:'Insufficient funds'};
const clickable=true;
console.log(JSON.stringify(''' + row + '''));
'''
        result = subprocess.run([shutil.which('node'), '-e', script], capture_output=True, text=True)
        self.assertEqual(0, result.returncode, result.stderr)
        html = json.loads(result.stdout)
        attrs = Tags(html).tags[0][1]
        self.assertNotIn('aria-label', attrs, 'An explicit name masks status, description and error detail')
        self.assertIn('Failed', html)
        self.assertIn('Insufficient funds', html)
        self.assertNotIn('title', attrs)

    def test_static_controls_have_no_hover_instructions(self):
        self.assertEqual([], [(tag, attrs.get('id'), attrs['title']) for tag, attrs in Tags(HTML).tags if attrs.get('title')])

    @unittest.skipUnless(shutil.which('node'), 'Node required')
    def test_custom_slots_keep_only_name_or_id_and_keyboard_action(self):
        start = re.search(r'function customSlotHTML\(', HTML).start()
        body = HTML[start:HTML.index('\n}', start) + 2]
        script = '''
const esc=s=>String(s??''), img=x=>x;
const ItemBadges={render:()=>''}, itemBadgesFor=()=>[];
const customHeldCount=()=>0;
const customEntry=id=>id==='7'?{name:'Test Hat',image_url:'hat.png'}:{};
''' + body + '''
console.log(JSON.stringify([customSlotHTML('7','offer',0),customSlotHTML('8','request',1)]));
'''
        result = subprocess.run([shutil.which('node'), '-e', script], capture_output=True, text=True)
        self.assertEqual(0, result.returncode, result.stderr)
        for html, expected in zip(json.loads(result.stdout), ('Test Hat', 'ID:8')):
            attrs = Tags(html).tags[0][1]
            self.assertEqual(expected, attrs.get('title'))
            self.assertEqual('Remove ' + expected, attrs['aria-label'])
            self.assertIn('onkeydown', attrs)
            self.assertIn('onclick', attrs)
