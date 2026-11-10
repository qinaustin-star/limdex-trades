"""Run the real credential-sync worker offline with fake browser boundaries."""
from pathlib import Path
import shutil
import subprocess
import unittest


NODE = shutil.which("node")
WORKER = Path(__file__).resolve().parents[1] / "extension" / "background.js"


@unittest.skipUnless(NODE, "Node required")
class ExtensionTooltipTest(unittest.TestCase):
    def test_errors_keep_diagnostics_in_logs_not_hover_text(self):
        driver = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.argv[1], 'utf8');
const event = {addListener(){}};
(async () => {
  for (const scenario of ['rejected', 'unreachable', 'success', 'logged-out']) {
    const titles = [], logs = [], badges = [], saved = [];
    const context = vm.createContext({
      console: {log: msg => logs.push(msg)},
      navigator: {userAgent: 'BROWSER_DIAGNOSTIC'},
      fetch: async () => ({ok:true, json:async () => ({id:42})}),
      chrome: {
        action: {
          setTitle: obj => titles.push(obj.title),
          setBadgeBackgroundColor(){}, setBadgeText: obj => badges.push(obj.text),
          onClicked:event,
        },
        storage: {local:{set: obj => saved.push(obj.lastSync)}},
        cookies: {
          get: async () => scenario === 'logged-out' ? null : {value:'offline-fixture'},
          getAll: async () => [], onChanged:event,
        },
        runtime: {
          id:'EXTENSION_DIAGNOSTIC', getManifest:() => ({version:'9.9.9'}),
          onInstalled:event, onStartup:event,
          sendNativeMessage:async () => {
            if (scenario === 'unreachable') throw Error('TRANSPORT_DIAGNOSTIC');
            return scenario === 'rejected'
              ? {ok:false,error:'HOST_REPLY_DIAGNOSTIC'} : {ok:true,updated:['user_id']};
          },
        },
      },
    });
    vm.runInContext(source, context);
    await vm.runInContext("syncNow('manual-click')", context);
    assert.equal(titles.length, 1);
    if (scenario === 'rejected' || scenario === 'unreachable') {
      for (const detail of ['HOST_REPLY_DIAGNOSTIC', 'TRANSPORT_DIAGNOSTIC',
                            'EXTENSION_DIAGNOSTIC', 'BROWSER_DIAGNOSTIC', '9.9.9'])
        assert(!titles[0].includes(detail), `${scenario}: diagnostic leaked into hover: ${detail}`);
      assert.match(titles[0], /host rejected|host unreachable/i);
      assert.equal(badges.at(-1), 'ERR');
      assert.equal(saved[0].ok, false);
      assert(logs.some(msg => msg.includes(scenario === 'rejected'
        ? 'HOST_REPLY_DIAGNOSTIC' : 'TRANSPORT_DIAGNOSTIC')));
      if (scenario === 'unreachable') assert(logs.some(msg => msg.includes('BROWSER_DIAGNOSTIC')));
    } else if (scenario === 'success') {
      assert.match(titles[0], /Credential sync OK @ .*\nreason=manual-click; updated: user_id/);
      assert.equal(badges.at(-1), 'OK');
    } else {
      assert.match(titles[0], /log into roblox\.com in this browser/);
      assert.equal(badges.at(-1), '!');
    }
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
"""
        result = subprocess.run([NODE, "-e", driver, str(WORKER)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
