"""Regression tests for trade send paths in core.roblox_api.

Covers: the 2FA challenge-mismatch re-POST that Roblox may ACCEPT (200 with a
tradeId) - the root cause of duplicate trades (L fix) - and the 429 classifier
that must NOT sleep-and-retry on Roblox code 14 (trade cap)."""
import base64
import json
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from core.roblox_api import RobloxClient
from core import rate_limits

TOTP_SECRET = "JBSWY3DPEHPK3PXP"


def _challenge_headers(header_id, metadata_id):
    metadata = base64.b64encode(json.dumps({"challengeId": metadata_id}).encode()).decode()
    return {"rblx-challenge-type": "twostepverification",
            "rblx-challenge-id": header_id,
            "rblx-challenge-metadata": metadata}


def _bare_client():
    rate_limits._deadlines.clear()  # Isolate synthetic server quotas between tests.
    c = object.__new__(RobloxClient)
    c.log_fn = lambda m: None
    c.opt_secret = TOTP_SECRET
    c.x_csrf_token = "tok"
    c.roblox_cookie = "cookie"
    c.stop_check = None
    c.roblox_session = mock.MagicMock()
    c.roblox_session.get.return_value = _resp(200, jbody={"id": 111})  # get_user_id
    c.your_user_id = 111  # TRADE resend builds senderOffer from this
    return c


def _resp(status, body="", headers=None, jbody=None):
    return SimpleNamespace(status_code=status, text=body, headers=headers or {},
                           json=lambda: jbody if jbody is not None else {})


class Test2faMismatchRepost(unittest.TestCase):
    def test_mismatch_repost_200_returns_true(self):
        """Roblox accepting the challenge-refresh re-POST must count as sent."""
        c = _bare_client()
        original = _resp(403, headers=_challenge_headers("hdr-1", "meta-1-different"))
        accepted = _resp(200, body='{"tradeId": 3963180796476386}',
                         jbody={"tradeId": 3963180796476386})
        fake_session = mock.MagicMock()
        fake_session.post.return_value = accepted
        with mock.patch.object(c, "get_csrf_token", return_value="fresh"), \
             mock.patch("core.roblox_api.requests.Session", return_value=fake_session), \
             mock.patch("core.roblox_api.time.sleep"):
            result = c.handle_2fa_challenge(original, {}, "bob", trade_type="UpTest1")
        self.assertTrue(result)
        fake_session.post.assert_called_once()

    def test_mismatch_repost_403_continues_to_totp(self):
        """When the re-POST returns a fresh 403 challenge, the TOTP flow runs."""
        c = _bare_client()
        original = _resp(403, headers=_challenge_headers("hdr-1", "meta-diff"))
        fresh = _resp(403, headers=_challenge_headers("fresh", "fresh"))
        fake_session = mock.MagicMock()
        # re-POST -> fresh 403; TWOSTEP -> token; CONTINUE -> ok; TRADE resend -> 200
        fake_session.post.side_effect = [
            fresh,
            _resp(200, jbody={"verificationToken": "vt"}),
            _resp(200, jbody={}),
            _resp(200, jbody={"tradeId": 42}),
        ]
        with mock.patch.object(c, "get_csrf_token", return_value="fresh"), \
             mock.patch("core.roblox_api.requests.Session", return_value=fake_session), \
             mock.patch("core.roblox_api.time.sleep"), \
             mock.patch("core.roblox_api.pyotp.TOTP") as totp:
            totp.return_value.now.return_value = "123456"
            result = c.handle_2fa_challenge(original, {}, "bob", trade_type="UpTest1")
        self.assertTrue(result)

    def test_mismatch_repost_other_status_still_fails(self):
        c = _bare_client()
        original = _resp(403, headers=_challenge_headers("hdr-1", "meta-diff"))
        fake_session = mock.MagicMock()
        fake_session.post.return_value = _resp(500, body="boom")
        with mock.patch.object(c, "get_csrf_token", return_value="fresh"), \
             mock.patch("core.roblox_api.requests.Session", return_value=fake_session), \
             mock.patch("core.roblox_api.time.sleep"):
            result = c.handle_2fa_challenge(original, {}, "bob")
        self.assertFalse(result)

    def test_mismatch_repost_exception_does_not_double_send(self):
        """A socket dying mid-re-POST is ambiguous (server may have created
        the trade) - must return False WITHOUT falling through to the final
        TRADE POST, which would send it a second time."""
        c = _bare_client()
        original = _resp(403, headers=_challenge_headers("hdr-1", "meta-diff"))
        fake_session = mock.MagicMock()
        fake_session.post.side_effect = ConnectionError("socket died")
        with mock.patch.object(c, "get_csrf_token", return_value="fresh"), \
             mock.patch("core.roblox_api.requests.Session", return_value=fake_session), \
             mock.patch("core.roblox_api.time.sleep"):
            result = c.handle_2fa_challenge(original, {}, "bob", trade_type="UpTest1")
        self.assertFalse(result)
        fake_session.post.assert_called_once()

    def test_mismatch_repost_429_code14_returns_trade_limit(self):
        """A 429 on the challenge-refresh re-POST must run through
        _classify_429: code 14 is terminal, never an ordinary False that
        re-enters the challenge for another POST."""
        c = _bare_client()
        original = _resp(403, headers=_challenge_headers("hdr-1", "meta-diff"))
        limited = _resp(429, jbody={"errors": [{"code": 14,
                                              "message": "too many trade requests"}]})
        fake_session = mock.MagicMock()
        fake_session.post.return_value = limited
        with mock.patch.object(c, "get_csrf_token", return_value="fresh"), \
             mock.patch("core.roblox_api.requests.Session", return_value=fake_session), \
             mock.patch("core.roblox_api.time.sleep"):
            result = c.handle_2fa_challenge(original, {}, "bob", trade_type="UpTest1")
        self.assertEqual(result, "TRADE_LIMIT")
        fake_session.post.assert_called_once()

    def test_mismatch_repost_generic_429_returns_retry(self):
        """A non-code-14 429 on the re-POST keeps generic rate-limit semantics."""
        c = _bare_client()
        original = _resp(403, headers=_challenge_headers("hdr-1", "meta-diff"))
        limited = _resp(429, jbody={"errors": [{"code": 8, "message": "slow down"}]})
        fake_session = mock.MagicMock()
        fake_session.post.return_value = limited
        with mock.patch.object(c, "get_csrf_token", return_value="fresh"), \
             mock.patch.object(c, "_stoppable_sleep") as slept, \
             mock.patch("core.roblox_api.requests.Session", return_value=fake_session), \
             mock.patch("core.roblox_api.time.sleep"):
            result = c.handle_2fa_challenge(original, {}, "bob", trade_type="UpTest1")
        self.assertEqual(result, "TOO_MANY_REQUESTS")
        slept.assert_not_called()
        fake_session.post.assert_called_once()


class TestTradeLimitPropagation(unittest.TestCase):
    def test_final_2fa_trade_429_code14_returns_trade_limit(self):
        """Code 14 on the final 2FA trade POST propagates to the caller."""
        c = _bare_client()
        original = _resp(403, headers=_challenge_headers("cid-1", "cid-1"))
        fake_session = mock.MagicMock()
        fake_session.post.side_effect = [
            _resp(200, jbody={"verificationToken": "vt"}),
            _resp(200, jbody={}),
            _resp(429, jbody={"errors": [{"code": 14,
                                          "message": "too many trade requests"}]}),
        ]
        with mock.patch.object(c, "get_csrf_token", return_value="fresh"), \
             mock.patch("core.roblox_api.requests.Session", return_value=fake_session), \
             mock.patch("core.roblox_api.time.sleep"), \
             mock.patch("core.roblox_api.pyotp.TOTP") as totp:
            totp.return_value.now.return_value = "123456"
            result = c.handle_2fa_challenge(original, {}, "bob", trade_type="UpTest1")
        self.assertEqual(result, "TRADE_LIMIT")
        self.assertEqual(fake_session.post.call_count, 3)

    def test_csrf_retry_429_code14_returns_trade_limit(self):
        """Code 14 on the CSRF-refresh retry POST propagates to the caller."""
        c = _bare_client()
        r = _resp(403, headers={"x-csrf-token": "new"}, jbody={})
        limited = _resp(429, jbody={"errors": [{"code": 14,
                                              "message": "too many trade requests"}]})
        c.roblox_session.post.return_value = limited
        out = c._handle_response(r, {}, {}, "bob", "1", "DownX1",
                                 lambda u, t: None, lambda u, t: None)
        self.assertEqual(out, "TRADE_LIMIT")

    def test_2fa_trade_limit_propagates_from_error_handler(self):
        c = _bare_client()
        r = _resp(403, headers={"rblx-challenge-type": "twostepverification"},
                  jbody={})
        with mock.patch.object(c, "handle_2fa_challenge",
                               return_value="TRADE_LIMIT"):
            out = c._handle_error_response(r, {}, "bob", "1", "T",
                                           lambda u, t: None, lambda u, t: None)
        self.assertEqual(out, "TRADE_LIMIT")


class Test2faLogHygiene(unittest.TestCase):
    OTP = "246810"
    TEXT_SENT = "RAW_BODY_SECRET_7f3a"
    MSG_SENT = "MESSAGE_TOKEN_9c2b"
    FD_SENT = "FIELDDATA_TOKEN_5d1e"

    def _secret_resp(self, status, headers=None):
        return _resp(status, body=self.TEXT_SENT, headers=headers,
                     jbody={"verificationToken": "vt-secret",
                            "errors": [{"code": 6, "message": self.MSG_SENT,
                                        "fieldData": [self.FD_SENT]}]})

    def _posts_for_stage(self, stage):
        fresh = _resp(403, headers=_challenge_headers("fresh", "fresh"))
        ok_twostep = _resp(200, jbody={"verificationToken": "vt"})
        ok_continue = _resp(200, jbody={})
        invalid_id = _resp(400, body="Invalid challenge ID " + self.TEXT_SENT,
                           jbody={})
        return {
            "repost": [self._secret_resp(500)],
            "twostep": [fresh, self._secret_resp(500)],
            "twostep_retry": [fresh, invalid_id, self._secret_resp(500)],
            "continue": [fresh, ok_twostep, self._secret_resp(500)],
            "trade": [fresh, ok_twostep, ok_continue, self._secret_resp(500)],
        }[stage]

    def test_otp_and_response_bodies_stay_out_of_logs(self):
        """At every 2FA stage the generated TOTP, raw response bodies and
        error message/fieldData values (which may carry verification tokens)
        must stay out of the log; the OTP itself still goes on the wire."""
        original = _resp(403, headers=_challenge_headers("hdr-1", "meta-diff"))
        for stage in ("repost", "twostep", "twostep_retry", "continue", "trade"):
            with self.subTest(stage=stage):
                c = _bare_client()
                c.park_cb = None
                logs = []
                c.log_fn = logs.append
                fake_session = mock.MagicMock()
                fake_session.post.side_effect = self._posts_for_stage(stage)
                with mock.patch.object(c, "get_csrf_token", return_value="fresh"), \
                     mock.patch.object(c, "_stoppable_sleep"), \
                     mock.patch("core.roblox_api.requests.Session",
                                return_value=fake_session), \
                     mock.patch("core.roblox_api.time.sleep"), \
                     mock.patch("core.roblox_api.pyotp.TOTP") as totp:
                    totp.return_value.now.return_value = self.OTP
                    result = c.handle_2fa_challenge(original, {}, "bob",
                                                    trade_type="UpTest1")
                self.assertFalse(result)
                blob = "\n".join(logs)
                self.assertNotIn(self.OTP, blob)
                self.assertNotIn(self.TEXT_SENT, blob)
                self.assertNotIn(self.MSG_SENT, blob)
                self.assertNotIn(self.FD_SENT, blob)
                if stage != "repost":
                    twostep = fake_session.post.call_args_list[1]
                    self.assertEqual(twostep.kwargs["json"]["code"], self.OTP)


class TestCsrfRefreshKeepsToken(unittest.TestCase):
    def test_failed_refresh_keeps_working_token(self):
        c = _bare_client()
        with mock.patch.object(c, "get_csrf_token", return_value=None):
            self.assertEqual(c._refresh_csrf_token(), "tok")
        self.assertEqual(c.x_csrf_token, "tok")

    def test_failed_refresh_with_no_token_returns_none(self):
        c = _bare_client()
        c.x_csrf_token = None
        with mock.patch.object(c, "get_csrf_token", return_value=None):
            self.assertIsNone(c._refresh_csrf_token())


class TestNoBlind403Repost(unittest.TestCase):
    def test_403_without_csrf_header_parses_instead_of_reposting(self):
        """A 403 carrying no fresh token (denied/moderation, not stale CSRF)
        must be parsed, never blindly re-POSTed."""
        c = _bare_client()
        r = _resp(403, body='denied', headers={},
                  jbody={"errors": [{"code": 0, "message": "denied"}]})
        out = c._handle_response(r, {}, {}, "bob", "1", "DownX1",
                                 lambda u, t: None, lambda u, t: None)
        self.assertFalse(out)
        c.roblox_session.post.assert_not_called()


class TestPartialFetchIsUnknown(unittest.TestCase):
    def test_cloud_v2_non200_returns_none(self):
        c = _bare_client()
        c.cloud_api_key = "KEY"
        with mock.patch("core.roblox_api.requests.get",
                        return_value=_resp(429, body="slow")):
            self.assertIsNone(c.fetch_cloud_v2_inventory(7))

    def test_cloud_v2_exception_returns_none(self):
        c = _bare_client()
        c.cloud_api_key = "KEY"
        with mock.patch("core.roblox_api.requests.get",
                        side_effect=ConnectionError("down")):
            self.assertIsNone(c.fetch_cloud_v2_inventory(7))

    def test_collectibles_exception_returns_none(self):
        c = _bare_client()
        c.roblox_session.get.side_effect = ConnectionError("down")
        self.assertIsNone(c.fetch_own_collectibles(111))


class TestClassify429(unittest.TestCase):
    def test_code_14_returns_trade_limit_without_sleep(self):
        c = _bare_client()
        r = _resp(429, jbody={"errors": [{"code": 14, "message": "too many trade requests"}]})
        with mock.patch("core.roblox_api.time.sleep") as slept:
            out = c._classify_429(r, "bob", "send")
        self.assertEqual(out, "TRADE_LIMIT")
        slept.assert_not_called()

    def test_plain_429_records_cooldown_and_returns_retry(self):
        c = _bare_client()
        r = _resp(429, jbody={"errors": [{"code": 8, "message": "slow down"}]})
        with mock.patch.object(c, "_stoppable_sleep") as slept:
            out = c._classify_429(r, "bob", "send")
        self.assertEqual(out, "TOO_MANY_REQUESTS")
        slept.assert_not_called()
        self.assertGreater(rate_limits.remaining(c._trade_rate_scope()), 0)

    def test_unparseable_write_rejection_is_not_automatically_retried(self):
        c = _bare_client()
        r = _resp(429, body="gateway said no")
        r.json = mock.MagicMock(side_effect=ValueError("not json"))
        with mock.patch.object(c, "_stoppable_sleep"):
            self.assertFalse(c._classify_429(r, "bob", "2FA"))


class TestClientStoppableSleep(unittest.TestCase):
    def test_returns_early_when_stop_requested(self):
        c = _bare_client()
        c.stop_check = lambda: True
        start = time.time()
        c._stoppable_sleep(30)
        self.assertLess(time.time() - start, 5)

    def test_sleeps_when_not_stopped(self):
        c = _bare_client()
        start = time.time()
        c._stoppable_sleep(0.3)
        self.assertGreaterEqual(time.time() - start, 0.25)


if __name__ == "__main__":
    unittest.main()
