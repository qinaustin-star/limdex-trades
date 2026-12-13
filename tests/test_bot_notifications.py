"""Isolated TradeBotService notification regressions (no client/session, no
run loop): _post_trade_card payload + real render path, live_webhook flow.

No test may touch the network: requests sessions and sockets are blocked in
setUp; item/tag/avatar art is synthetic.
"""
import io
import socket
import unittest
from unittest import mock
from types import SimpleNamespace

import requests

from core import discord_bot, trade_card
import executor.trade_bot as tb


def _block_net(self):
    for p in (mock.patch.object(requests.sessions.Session, "request",
                                side_effect=AssertionError("network")),
              mock.patch.object(socket.socket, "connect",
                                side_effect=AssertionError("network"))):
        p.start()
        self.addCleanup(p.stop)


def _fake_art():
    from PIL import Image
    return Image.new("RGBA", (40, 40), (10, 20, 30, 255))


def _obj(log=None):
    import threading
    o = tb.TradeBotService.__new__(tb.TradeBotService)
    o._stop_event = threading.Event()
    o.bot_token = "t"
    o.bot_channel = "c"
    o.client = SimpleNamespace(
        rolimons_item_values={"1365767": ["Audit", "", 12000, 18000]})
    o._item_name = lambda asset_id: "Audit"
    o.print = log or (lambda text: None)
    return o


class TestPostTradeCard(unittest.TestCase):
    def setUp(self):
        _block_net(self)

    def test_payload_shape_and_totals(self):
        seen = {}
        def cap(token, channel, payload, files=None):
            seen["p"] = payload
            seen["f"] = files
            return True, 200, 0
        pseudo = {}
        def render(trade):
            pseudo.update(trade)
            return b"png"
        with mock.patch.object(trade_card, "render_trade_card",
                               side_effect=render), \
             mock.patch.object(discord_bot, "post", side_effect=cap):
            _obj()._post_trade_card(1, "Audit", {"1365767": {"qty": 1}}, 123,
                                    {"1365767": {"qty": 1}}, 456)
        self.assertEqual((pseudo["offer_value"], pseudo["offer_rap"]),
                         (18000, 12000))
        self.assertEqual((pseudo["request_value"], pseudo["request_rap"]),
                         (18000, 12000))
        self.assertEqual(pseudo["request_robux"], 456)
        self.assertEqual(pseudo["offer_robux"], 123)
        p = seen["p"]
        self.assertEqual(p["flags"], 32768)
        self.assertNotIn("username", p)
        self.assertNotIn("embeds", p)
        self.assertEqual(p["allowed_mentions"], {"parse": []})
        self.assertIsNotNone(seen["f"])

    def test_optional_pricing_is_display_only_and_reaches_renderer(self):
        pricing={"basis":"routility_usd","unit":"usd","offer_value":None,
                 "request_value":"3.25","complete":False}
        seen={}
        with mock.patch.object(trade_card,"render_trade_card",
                               side_effect=lambda trade: seen.update(trade) or b"png"),\
             mock.patch.object(discord_bot,"post",return_value=(True,200,0)):
            _obj()._post_trade_card(1,"Audit",{"1365767":{"qty":1}},100,
                                    {"1365767":{"qty":1}},0,pricing=pricing)
        self.assertEqual(seen["pricing"],pricing)
        self.assertEqual(seen["offer_robux"],100)
        self.assertEqual(seen["offer_value"],18000)

    def test_sender_freezes_and_forwards_badges_without_redundant_projected_flag(self):
        badges = {"1365767": ["hyped", "projected"]}
        service = _obj()
        service.set_pricing_context({"DownA": {"item_badges": badges}})
        badges["1365767"].clear()
        frozen = service._pricing_context_by_group["DownA"]
        seen = {}
        with mock.patch.object(trade_card, "render_trade_card",
                               side_effect=lambda trade: seen.update(trade) or b"png"), \
                mock.patch.object(discord_bot, "post", return_value=(True, 200, 0)):
            service._post_trade_card(1, "Audit", {"1365767": {"qty": 1}}, 0,
                                     {"1365767": {"qty": 1}}, 0, pricing=frozen)
        self.assertEqual(seen["offer_items"][0]["badges"], ["hyped", "projected"])
        self.assertTrue(seen["offer_items"][0]["is_projected"])
        self.assertEqual(seen["request_items"][0]["badges"], ["hyped", "projected"])

    def test_explicit_empty_badges_override_legacy_projected_flags(self):
        service = _obj()
        service.client.rolimons_item_values["1365767"] = ["Audit", "", 12000, 18000,
                                                          1, 2, 1, 1, 1]
        seen = {}
        pricing = {"item_badges": {"1365767": []}}
        with mock.patch.object(trade_card, "render_trade_card",
                               side_effect=lambda trade: seen.update(trade) or b"png"), \
                mock.patch.object(discord_bot, "post", return_value=(True, 200, 0)):
            service._post_trade_card(1, "Audit", {"1365767": 1}, 0,
                                     {"1365767": 1}, 0, pricing=pricing)
        self.assertEqual(seen["offer_items"][0]["badges"], [])
        self.assertFalse(seen["offer_items"][0]["is_projected"])

    def test_usd_card_has_complete_aware_addon_without_replacing_robux(self):
        from PIL import Image, ImageDraw
        texts=[]
        orig_text=ImageDraw.ImageDraw.text
        def spy(draw,xy,text,*args,**kwargs):
            texts.append(str(text)); return orig_text(draw,xy,text,*args,**kwargs)
        trade={"player_name":"Audit","player_id":1,
               "offer_items":[{"id":1365767,"name":"Audit","value":18000,"rap":12000,"is_tag":False}],
               "request_items":[{"id":1365767,"name":"Audit","value":18000,"rap":12000,"is_tag":False}],
               "offer_value":18000,"offer_rap":12000,"offer_robux":100,
               "request_value":18000,"request_rap":12000,"request_robux":0,
               "pricing":{"basis":"routility_usd","unit":"usd","offer_value":None,
                          "request_value":"3.25","complete":False,"usd_available":True,
                          "offer_usd":None,"request_usd":"3.25"}}
        with mock.patch.object(ImageDraw.ImageDraw,"text",spy),\
             mock.patch.object(trade_card,"_img_for",return_value=_fake_art()),\
             mock.patch.object(trade_card,"_avatar_for",return_value=_fake_art()),\
             mock.patch.object(trade_card,"_robux_img",return_value=_fake_art()):
            png=trade_card.render_trade_card(trade)
        im=Image.open(io.BytesIO(png))
        self.assertEqual(im.height,316)
        self.assertIn("USD",texts)
        self.assertIn("—",texts)
        self.assertIn("$3.25",texts)
        self.assertIn("100",texts)

    def test_real_render_path_robux_rows(self):
        """End-to-end: _post_trade_card -> real render_trade_card with
        synthetic art. Requesting-side totals must include 456, offer side
        123, and a request-robux-only card must be 298px tall."""
        from PIL import Image, ImageDraw
        for offer_robux, req_robux in ((123, 456), (0, 456)):
            texts = []
            orig_text = ImageDraw.ImageDraw.text
            def spy(self, xy, text, *a, **k):
                texts.append((xy[0], str(text)))
                return orig_text(self, xy, text, *a, **k)
            seen = {}
            with mock.patch.object(ImageDraw.ImageDraw, "text", spy), \
                 mock.patch.object(trade_card, "_img_for",
                                   return_value=_fake_art()), \
                 mock.patch.object(trade_card, "_avatar_for",
                                   return_value=_fake_art()), \
                 mock.patch.object(trade_card, "_tag_img",
                                   return_value=_fake_art()), \
                 mock.patch.object(trade_card, "_robux_img",
                                   return_value=_fake_art()), \
                 mock.patch.object(discord_bot, "post",
                                   side_effect=lambda *a, **k:
                                   (seen.__setitem__("f", a[3] if len(a) > 3
                                                     else k.get("files")),
                                    (True, 200, 0))[1]):
                _obj()._post_trade_card(1, "Audit", {"1365767": {"qty": 1}},
                                        offer_robux, {"1365767": {"qty": 1}},
                                        req_robux)
            png = seen["f"]["files[0]"][1]
            self.assertTrue(png.startswith(b"\x89PNG"))
            im = Image.open(io.BytesIO(png))
            self.assertEqual(im.width, 1096)
            self.assertEqual(im.height, 298)
            # requesting column starts at x=568 (pad+col_w+40); the offer
            # column lives inside x<568
            self.assertTrue(any(t == "456" and x > 568 for x, t in texts),
                            "requesting robux row missing")
            if offer_robux:
                self.assertTrue(any(t == "123" and x < 568
                                    for x, t in texts),
                                "offer robux row missing")

    def test_render_none_no_post(self):
        logs = []
        with mock.patch.object(trade_card, "render_trade_card",
                               return_value=None), \
             mock.patch.object(discord_bot, "post") as post:
            _obj(logs.append)._post_trade_card(1, "Audit", {}, 0, {}, 0)
        post.assert_not_called()
        self.assertTrue(any("no image" in str(x) for x in logs))

    def test_401_logged(self):
        logs = []
        with mock.patch.object(trade_card, "render_trade_card",
                               return_value=b"png"), \
             mock.patch.object(discord_bot, "post",
                               return_value=(False, 401, 0)):
            _obj(logs.append)._post_trade_card(1, "Audit", {}, 0, {}, 0)
        self.assertTrue(any("401" in str(x) for x in logs))

    def test_missing_creds_skip(self):
        o = _obj()
        o.bot_token = ""
        with mock.patch.object(discord_bot, "post") as post:
            o._post_trade_card(1, "Audit", {}, 0, {}, 0)
        post.assert_not_called()


class TestLiveWebhook(unittest.TestCase):
    def setUp(self):
        _block_net(self)

    def _obj_live(self, logs):
        o = _obj(logs.append)
        o._live_last = 0
        o._live_msg_id = "123"
        o._live_title = "t"
        o._live_desc = "d"
        o._live_color = 1
        o._live_candidates = 0
        o._status = {}
        return o

    def test_create_then_throttle_then_patch(self):
        logs = []
        o = self._obj_live(logs)
        o._live_msg_id = None
        with mock.patch.object(discord_bot, "create",
                               return_value="mid") as create, \
             mock.patch.object(discord_bot, "patch",
                               return_value=(True, 200)) as patch:
            o.live_webhook(force=True)
            o.live_webhook()  # throttled (<4s): no second call
            o._live_last = 0
            o.live_webhook(force=True)
        self.assertEqual(create.call_count, 1)
        self.assertEqual(patch.call_count, 1)
        self.assertEqual(o._live_msg_id, "mid")
        self.assertFalse(any("failed" in str(x) for x in logs))

    def test_patch_403_retains_id_and_logs(self):
        logs = []
        o = self._obj_live(logs)
        with mock.patch.object(discord_bot, "patch",
                               return_value=(False, 403)):
            o.live_webhook(force=True)
        self.assertEqual(o._live_msg_id, "123")
        self.assertTrue(any("403" in str(x) for x in logs))

    def test_patch_404_resets_id(self):
        logs = []
        o = self._obj_live(logs)
        with mock.patch.object(discord_bot, "patch",
                               return_value=(False, 404)):
            o.live_webhook(force=True)
        self.assertIsNone(o._live_msg_id)


if __name__ == "__main__":
    unittest.main()
