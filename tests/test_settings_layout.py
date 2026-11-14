"""The Settings reorganization preserves every editor path and stored value."""
import json
from pathlib import Path
import re
import subprocess
import unittest

from tests.test_send_ux import NODE

ROOT=Path(__file__).resolve().parents[1]


@unittest.skipUnless(NODE,"Node required")
class SettingsLayoutTest(unittest.TestCase):
    def test_previous_nine_groups_keep_all_existing_fields_once_without_mutating_inputs(self):
        template=(ROOT/"webui/templates/index.html").read_text(encoding="utf-8")
        groups=json.loads(re.search(r"const SET_GROUPS = (\[.*?\n\]);",template,re.S)[1])
        script="const layout=require('./webui/static/settings-layout.js');const groups="+json.dumps(groups)+";"
        script+="const before=JSON.stringify(groups),out=layout.groups(groups);console.log(JSON.stringify({out,unchanged:before===JSON.stringify(groups)}));"
        result=subprocess.run([NODE,"-e",script],cwd=ROOT,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        result=json.loads(result.stdout)
        self.assertEqual([title for title,_ in result["out"]],["Credentials","Discord","Rolimons Drop Detection","Routility Drop Detection","Pricing","Downgrade","Upgrade","Sender"])
        original=[path for _,paths in groups for path in paths]
        regrouped=[path for _,sections in result["out"] for _,paths in sections for path in paths]
        self.assertCountEqual(original,regrouped)
        self.assertEqual(len(regrouped),len(set(regrouped)))
        self.assertTrue(result["unchanged"])

    def test_usd_eligibility_is_settings_only_and_override_header_is_provider_neutral(self):
        template=(ROOT/"webui/templates/index.html").read_text(encoding="utf-8")
        combo=template.split('id="targetModal"',1)[1].split('<!-- custom trade popup',1)[0]
        groups=json.loads(re.search(r"const SET_GROUPS = (\[.*?\n\]);",template,re.S)[1])
        pricing=next(paths for title,paths in groups if title=="Pricing")
        self.assertIn("pricing.basis_inputs.routility_usd.usd_options",pricing)
        self.assertNotIn("usdIncludeValued",combo)
        self.assertNotIn("usdIncludeUnvalued",combo)
        self.assertIn('id="overrideHeading">Override Value</th>',template)
        for old in ("Only Make Combos With These Item IDs", "Max Single Received Item Value",
                    "Only Upgrade To These Item IDs", "Start Delay (Minutes, or Auto)",
                    "Delay Between Trade Types (s)", "Delay Between Users (s)"):
            self.assertNotIn(old,template)
        for new in ("Whitelisted Downgrades", "Max Item Value", "Whitelisted Upgrades",
                    "Start Delay (Minutes/Auto)", "Trade Types Delay (s)", "User Delay (s)"):
            self.assertIn(new,template)
        self.assertIn("toggleSettingsSecret",template)
        self.assertIn('"app.user_id","credentials.roblox_cookie"',template)
