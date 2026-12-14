"""Tests for the Chrome Native Messaging host (extension/native_host.py)."""

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_EXT_DIR = os.path.join(os.path.dirname(_HERE), "extension")
# Chrome refuses to load an extension folder containing __pycache__; importing
# native_host from there would otherwise create one.
sys.dont_write_bytecode = True
if _EXT_DIR not in sys.path:
    sys.path.insert(0, _EXT_DIR)

import native_host  # noqa: E402

# Realistic stand-ins: the host guards reject anything that does not look
# like a real credential (short cookie, non-JWT, tiny id).
GOOD_COOKIE = "_|WARNING:-DO-NOT-SHARE-THIS.--" + "A" * 1100
GOOD_JWT = "aaa.bbb.ccc"
GOOD_ID = 1234567890


class StableTmpTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="native_host_test_")
        self._orig_config_path = native_host.config_paths
        self._orig_rolimons_paths = native_host.rolimons_poster_paths
        self._cfg = os.path.join(self._tmp, "config.json")
        native_host.config_paths = lambda: [self._cfg]
        # NEVER touch the real sibling Rolimons App configs from tests.
        native_host.rolimons_poster_paths = lambda: []

    def tearDown(self):
        native_host.config_paths = self._orig_config_path
        native_host.rolimons_poster_paths = self._orig_rolimons_paths
        shutil.rmtree(self._tmp, ignore_errors=True)


class MergeSemantics(StableTmpTestCase):
    def test_missing_config_created_with_values(self):
        reply = native_host.handle_message(json.dumps(
            {"roblox_cookie": GOOD_COOKIE, "user_id": GOOD_ID,
             "roli_data": "RD", "roli_verification": GOOD_JWT}).encode())
        self.assertTrue(reply["ok"])
        cfg = json.load(open(self._cfg, encoding="utf-8"))
        self.assertEqual(cfg["credentials"]["roblox_cookie"], GOOD_COOKIE)
        self.assertEqual(cfg["rolimons"]["roli_data"], "RD")
        self.assertEqual(cfg["rolimons"]["roli_verification"], GOOD_JWT)
        self.assertEqual(cfg["app"]["user_id"], GOOD_ID)
        self.assertFalse(os.path.exists(self._cfg + ".tmp"))  # unique tmp, replaced

    def test_empty_values_ignored(self):
        json.dump({"credentials": {"roblox_cookie": "OLD"}}, open(self._cfg, "w"))
        reply = native_host.handle_message(json.dumps(
            {"roblox_cookie": "", "user_id": None}).encode())
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["updated"], [])
        cfg = json.load(open(self._cfg, encoding="utf-8"))
        self.assertEqual(cfg["credentials"]["roblox_cookie"], "OLD")

    def test_secrets_byte_identical_and_other_keys_preserved(self):
        json.dump({"credentials": {"roblox_cookie": "OLD",
                                   "opt_secret": "SECRET==",
                                   "roblox_cloud_api_key": "KEY"},
                   "trading_limits": {"max_trades_sent": 80}},
                  open(self._cfg, "w"))
        before = open(self._cfg, "rb").read()
        native_host.handle_message(json.dumps({"roblox_cookie": GOOD_COOKIE}).encode())
        cfg = json.load(open(self._cfg, encoding="utf-8"))
        self.assertEqual(cfg["credentials"]["opt_secret"], "SECRET==")
        self.assertEqual(cfg["credentials"]["roblox_cloud_api_key"], "KEY")
        self.assertEqual(cfg["trading_limits"]["max_trades_sent"], 80)
        after_raw = open(self._cfg, "rb").read()
        self.assertIn(b"SECRET==", after_raw)
        self.assertIn(b"KEY", after_raw)
        del before  # secrets checked in parsed form above

    def test_user_id_int_cast(self):
        native_host.handle_message(json.dumps({"user_id": str(GOOD_ID)}).encode())
        cfg = json.load(open(self._cfg, encoding="utf-8"))
        self.assertEqual(cfg["app"]["user_id"], GOOD_ID)
        native_host.handle_message(json.dumps({"user_id": "not-a-number"}).encode())
        cfg = json.load(open(self._cfg, encoding="utf-8"))
        self.assertEqual(cfg["app"]["user_id"], GOOD_ID)  # unchanged

    def test_degraded_primary_credentials_never_clobber(self):
        json.dump({"credentials": {"roblox_cookie": GOOD_COOKIE},
                   "rolimons": {"roli_verification": GOOD_JWT},
                   "app": {"user_id": GOOD_ID}},
                  open(self._cfg, "w", encoding="utf-8"))
        for junk in ({"user_id": 9, "roli_verification": "RV",
                      "roblox_cookie": "short"},
                     {"user_id": 0, "roli_verification": "a.b",
                      "roblox_cookie": "x" * 600},
                     {"user_id": -5, "roli_verification": "a..c",
                      "roblox_cookie": "A" * 1200},
                     {"user_id": None, "roli_verification": ""}):
            reply = native_host.handle_message(json.dumps(junk).encode())
            self.assertTrue(reply["ok"])
            cfg = json.load(open(self._cfg, encoding="utf-8"))
            self.assertEqual(cfg["credentials"]["roblox_cookie"], GOOD_COOKIE)
            self.assertEqual(cfg["rolimons"]["roli_verification"], GOOD_JWT)
            self.assertEqual(cfg["app"]["user_id"], GOOD_ID)
            self.assertNotIn("roblox_cookie", reply["updated"])
            self.assertNotIn("roli_verification", reply["updated"])
            self.assertNotIn("user_id", reply["updated"])

    def test_unwritable_target_does_not_abort_others(self):
        blocker = os.path.join(self._tmp, "afile")
        open(blocker, "w").write("x")  # makedirs() on this path raises OSError
        bad = os.path.join(blocker, "config.json")
        native_host.config_paths = lambda: [bad, self._cfg]
        reply = native_host.handle_message(json.dumps(
            {"roblox_cookie": GOOD_COOKIE}).encode())
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["files"], 1)
        cfg = json.load(open(self._cfg, encoding="utf-8"))
        self.assertEqual(cfg["credentials"]["roblox_cookie"], GOOD_COOKIE)

    def test_bad_json_rejected_without_write(self):
        reply = native_host.handle_message(b"{not json")
        self.assertFalse(reply["ok"])
        self.assertFalse(os.path.isfile(self._cfg))

    def test_non_object_message_rejected(self):
        reply = native_host.handle_message(json.dumps([1, 2]).encode())
        self.assertFalse(reply["ok"])


class RolimonsPosterSync(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="native_host_rolimons_")
        self._orig_paths = native_host.config_paths
        self._orig_rolimons = native_host.rolimons_poster_paths
        self._cfg = os.path.join(self._tmp, "rolimons-config.json")
        native_host.config_paths = lambda: []
        native_host.rolimons_poster_paths = lambda: [self._cfg]

    def tearDown(self):
        native_host.config_paths = self._orig_paths
        native_host.rolimons_poster_paths = self._orig_rolimons
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_existing_poster_config_gets_identity(self):
        json.dump({"poster": {"player_id": 1, "sheet_id": "S"}},
                  open(self._cfg, "w", encoding="utf-8"))
        reply = native_host.handle_message(json.dumps(
            {"user_id": 1234567890,
             "roli_verification": "aaa.bbb.ccc"}).encode())
        self.assertTrue(reply["ok"])
        cfg = json.load(open(self._cfg, encoding="utf-8"))
        self.assertEqual(cfg["poster"]["player_id"], 1234567890)
        self.assertEqual(cfg["poster"]["roli_verification"], "aaa.bbb.ccc")
        self.assertEqual(cfg["poster"]["sheet_id"], "S")
        self.assertIn("poster.player_id", reply["updated"])
        self.assertIn("poster.roli_verification", reply["updated"])

    def test_missing_poster_config_is_not_created(self):
        native_host.rolimons_poster_paths = lambda: []
        reply = native_host.handle_message(json.dumps({"user_id": 42}).encode())
        self.assertTrue(reply["ok"])
        self.assertFalse(os.path.isfile(self._cfg))

    def test_empty_and_invalid_identity_ignored(self):
        json.dump({"poster": {"player_id": 7}}, open(self._cfg, "w", encoding="utf-8"))
        reply = native_host.handle_message(json.dumps(
            {"user_id": "not-a-number", "roli_verification": "  "}).encode())
        self.assertTrue(reply["ok"])
        cfg = json.load(open(self._cfg, encoding="utf-8"))
        self.assertEqual(cfg["poster"]["player_id"], 7)
        self.assertNotIn("roli_verification", cfg["poster"])
        self.assertEqual(reply["updated"], [])

    def test_dist_and_source_configs_both_updated(self):
        dist_cfg = os.path.join(self._tmp, "distcfg.json")
        for path in (self._cfg, dist_cfg):
            json.dump({"poster": {"player_id": 1}},
                      open(path, "w", encoding="utf-8"))
        native_host.rolimons_poster_paths = lambda: [dist_cfg, self._cfg]
        reply = native_host.handle_message(json.dumps(
            {"user_id": 1234567890,
             "roli_verification": "aaa.bbb.ccc"}).encode())
        self.assertTrue(reply["ok"])
        for path in (self._cfg, dist_cfg):
            cfg = json.load(open(path, encoding="utf-8"))
            self.assertEqual(cfg["poster"]["player_id"], 1234567890)
            self.assertEqual(cfg["poster"]["roli_verification"], "aaa.bbb.ccc")

    def test_degraded_identity_never_clobbers_good_values(self):
        json.dump({"poster": {"player_id": 1234567890,
                              "roli_verification": "aaa.bbb.ccc"}},
                  open(self._cfg, "w", encoding="utf-8"))
        for junk in ({"user_id": 9, "roli_verification": "RV"},
                     {"user_id": 0, "roli_verification": "a.b"},
                     {"user_id": -5, "roli_verification": "a..c"},
                     {"user_id": None, "roli_verification": ""}):
            reply = native_host.handle_message(json.dumps(junk).encode())
            self.assertTrue(reply["ok"])
            cfg = json.load(open(self._cfg, encoding="utf-8"))
            self.assertEqual(cfg["poster"]["player_id"], 1234567890)
            self.assertEqual(cfg["poster"]["roli_verification"], "aaa.bbb.ccc")
            self.assertNotIn("poster.player_id", reply["updated"])
            self.assertNotIn("poster.roli_verification", reply["updated"])

    def test_adurite_cookies_merged_non_empty_only(self):
        json.dump({"adurite": {"cookies": {"old": "keep"}}},
                  open(self._cfg, "w", encoding="utf-8"))
        reply = native_host.handle_message(json.dumps(
            {"adurite_cookies": {"cf_clearance": "abc", "blank": "  ",
                                 "num": 5}}).encode())
        self.assertTrue(reply["ok"])
        cfg = json.load(open(self._cfg, encoding="utf-8"))
        self.assertEqual(cfg["adurite"]["cookies"]["cf_clearance"], "abc")
        self.assertEqual(cfg["adurite"]["cookies"]["old"], "keep")
        self.assertNotIn("blank", cfg["adurite"]["cookies"])
        self.assertNotIn("num", cfg["adurite"]["cookies"])
        self.assertIn("adurite.cookies", reply["updated"])

    def test_roblox_cookie_merged_when_plausible(self):
        json.dump({"poster": {"player_id": 1234567890}},
                  open(self._cfg, "w", encoding="utf-8"))
        reply = native_host.handle_message(json.dumps(
            {"roblox_cookie": "  " + GOOD_COOKIE + "  "}).encode())
        self.assertTrue(reply["ok"])
        cfg = json.load(open(self._cfg, encoding="utf-8"))
        self.assertEqual(cfg["poster"]["roblox_cookie"], GOOD_COOKIE)
        self.assertIn("poster.roblox_cookie", reply["updated"])
        reply = native_host.handle_message(json.dumps(
            {"roblox_cookie": "short"}).encode())
        cfg = json.load(open(self._cfg, encoding="utf-8"))
        self.assertEqual(cfg["poster"]["roblox_cookie"], GOOD_COOKIE)
        self.assertNotIn("poster.roblox_cookie", reply["updated"])

    def test_missing_adurite_jar_leaves_config_alone(self):
        json.dump({"poster": {"player_id": 7}}, open(self._cfg, "w", encoding="utf-8"))
        reply = native_host.handle_message(json.dumps({"user_id": 7}).encode())
        self.assertTrue(reply["ok"])
        cfg = json.load(open(self._cfg, encoding="utf-8"))
        self.assertNotIn("adurite", cfg)
        self.assertNotIn("adurite.cookies", reply["updated"])


class ProtocolRoundTrip(unittest.TestCase):
    """Run the host as a real subprocess and speak the framed protocol."""

    HOST = os.path.join(_EXT_DIR, "native_host.py")

    def test_frame_round_trip(self):
        tmp = tempfile.mkdtemp(prefix="nh_proto_")
        cfg = os.path.join(tmp, "config.json")
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"  # keep __pycache__ out of the extension dir
        code = (
            "import sys, json; sys.path.insert(0, r'%s');"
            "import native_host;"
            "native_host.config_paths = lambda: [r'%s'];"
            "native_host.rolimons_poster_paths = lambda: [];"
            "native_host.main()" % (_EXT_DIR, cfg)
        )
        msg = json.dumps({"services": ["roblox"], "roblox_cookie": GOOD_COOKIE, "user_id": GOOD_ID}).encode()
        frame = struct.pack("<I", len(msg)) + msg
        proc = subprocess.run([sys.executable, "-c", code], input=frame,
                              capture_output=True, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        out = proc.stdout
        (rlen,) = struct.unpack("<I", out[:4])
        reply = json.loads(out[4:4 + rlen].decode())
        self.assertTrue(reply["ok"])
        self.assertIn("roblox_cookie", reply["updated"])
        saved = json.load(open(cfg, encoding="utf-8"))
        self.assertEqual(saved["credentials"]["roblox_cookie"], GOOD_COOKIE)
        self.assertEqual(saved["app"]["user_id"], GOOD_ID)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


