import importlib
import unittest
from types import SimpleNamespace
from unittest import mock

import requests
from requests.adapters import BaseAdapter
from core import rate_limits as rate
from core.updates import VERSION

URL = "https://routility.io/api/public/players"


class RoutilityHttpTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("core.routility_http"),
                             "Shared public request admission is missing")
        self.http = importlib.import_module("core.routility_http")
        self.now = 0.0
        self.sleeps = []
        self.http._starts.clear()
        rate._deadlines.pop(self.http._SCOPE, None)
        self.addCleanup(self.http._starts.clear)
        self.addCleanup(lambda: rate._deadlines.pop(self.http._SCOPE, None))
        for target, value in (("time.monotonic", lambda: self.now),
                              ("time.sleep", self.sleep)):
            p = mock.patch(target, value)
            p.start()
            self.addCleanup(p.stop)

    def sleep(self, delay):
        self.sleeps.append(delay)
        self.now += delay

    def session(self, statuses=(200,), headers=None):
        calls = []
        responses = iter(statuses)
        def get(url, **kwargs):
            calls.append((self.now, url, kwargs))
            status = next(responses)
            if isinstance(status, Exception):
                raise status
            return SimpleNamespace(status_code=status, headers=headers or {}, url=url)
        return SimpleNamespace(get=get), calls

    def test_shared_rolling_budget_has_no_per_request_delay(self):
        a, calls = self.session((200,)*91)
        b, other = self.session()
        for _ in range(90):
            self.http.get(URL, session=a)
        self.assertEqual(self.sleeps, [])
        self.http.get(URL, session=b)
        self.assertEqual(other[0][0], 60)
        self.assertEqual(len(calls), 90)
        self.assertFalse(calls[0][2]["allow_redirects"])

    def test_long_server_wait_shared_between_catalog_and_players(self):
        s, calls = self.session((429,200), {"rEtRy-AfTeR":"1337"})
        self.http.get(URL,session=s)
        self.assertEqual([x[0] for x in calls], [0,1337])
        self.assertEqual(sum(self.sleeps), 1337)

    def test_http_date_uses_server_clock_and_success_zero_defers_next_call(self):
        h={"Retry-After":"Wed, 18 Nov 2026 00:01:00 GMT",
           "Date":"Wed, 18 Nov 2026 00:00:00 GMT", "X-RateLimit-Remaining":"0"}
        s,calls=self.session((200,200),h)
        self.http.get(URL,session=s)
        self.assertEqual(calls[0][0],0)
        self.http.get(URL,session=s)
        self.assertEqual(calls[1][0],60)

    def test_stop_during_cooldown_does_not_forget_it_or_send(self):
        s,calls=self.session((429,),{"Retry-After":"120"})
        with self.assertRaises(self.http.RoutilityRequestStopped):
            self.http.get(URL,session=s,stop_check=lambda:self.now>=1)
        self.assertEqual(len(calls),1)
        self.assertGreater(rate.remaining(self.http._SCOPE),118)
        t, more=self.session()
        self.http.get(URL,session=t)
        self.assertEqual(more[0][0],120)

    def test_successful_response_can_delay_the_other_public_feed(self):
        s, calls = self.session(headers={"Retry-After": "17"})
        self.http.get(URL, session=s)
        other, more = self.session()
        self.http.get("https://routility.io/api/public/items", session=other)
        self.assertEqual([calls[0][0], more[0][0]], [0, 17])

    def test_date_on_rejection_respects_age_and_does_not_retry(self):
        s, calls = self.session((403,), {
            "Retry-After": "Wed, 18 Nov 2026 00:01:00 GMT",
            "Date": "Wed, 18 Nov 2026 00:00:00 GMT", "Age": "8"})
        with self.assertRaises(self.http.RoutilityRequestError):
            self.http.get(URL, session=s)
        self.assertEqual(len(calls), 1)
        self.assertEqual(rate.remaining(self.http._SCOPE), 52)

    def test_challenge_stops_and_defers_both_feeds_without_retry(self):
        for extra, seconds in (({}, 60), ({"Retry-After": "185"}, 185)):
            s, calls = self.session((403,), {"cf-mitigated": "challenge", **extra})
            with self.assertRaises(self.http.RoutilityRequestError):
                self.http.get(URL, session=s)
            self.assertEqual(len(calls), 1)
            self.assertEqual(rate.remaining(self.http._SCOPE), seconds)
            other, more = self.session()
            self.http.get("https://routility.io/api/public/items", session=other)
            self.assertEqual(more[0][0] - calls[0][0], seconds)

    def test_auth_challenge_and_unapproved_urls_never_retry(self):
        for status,h in ((401,{}),(403,{}),(200,{"cf-mitigated":"challenge"})):
            s,calls=self.session((status,),h)
            with self.assertRaises(self.http.RoutilityRequestError):
                self.http.get(URL,session=s)
            self.assertEqual(len(calls),1)
        s,calls=self.session()
        with self.assertRaises(self.http.RoutilityRequestError):
            self.http.get("https://example.invalid/api/public/players",session=s)
        self.assertEqual(calls,[])

    def test_transient_budget_is_three_and_unknown_reset_units_are_ignored(self):
        s,calls=self.session((requests.Timeout(),502,503))
        with self.assertRaises(self.http.RoutilityRequestError):
            self.http.get(URL,session=s)
        self.assertEqual(len(calls),3)
        self.http._starts.clear()
        rate._deadlines.clear()
        s,calls=self.session((200,200),{"x-ratelimit-remaining":"0","x-ratelimit-reset":"1799999999"})
        self.http.get(URL,session=s)
        before=self.now
        self.http.get(URL,session=s)
        self.assertAlmostEqual(self.now-before,60)

    def test_prepared_requests_never_attach_jar_or_environment_credentials(self):
        sent=[]
        session=requests.Session()
        self.addCleanup(session.close)
        session.cookies.set("synthetic","must-not-leave",domain="routility.io",path="/")
        class Capture(BaseAdapter):
            def send(self,request,**kwargs):
                sent.append(dict(request.headers))
                response=requests.Response()
                response.status_code=200
                response.url=request.url
                response.request=request
                response._content=b"{}"
                # Simulates a cookie retained from a previous public response.
                session.cookies.set("response_cookie","private",domain="routility.io",path="/")
                return response
            def close(self):
                pass
        session.mount("https://",Capture())
        with mock.patch("requests.sessions.get_netrc_auth",
                        return_value=("synthetic-netrc","must-not-leave")):
            for _ in range(2):
                self.http.get(URL,session=session)
        for headers in sent:
            self.assertFalse(headers.get("Cookie"),headers)
            self.assertNotIn("Authorization",headers)
            self.assertEqual(headers["User-Agent"], f"Limdex-Trades/{VERSION}")
