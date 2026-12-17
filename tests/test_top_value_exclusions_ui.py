from copy import deepcopy
import os
from pathlib import Path
import unittest
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
from tests.offline_badge_ui import app
from core.config import _DEFAULTS


class RecipientControlUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p=sync_playwright().start()
        cls.browser=cls.p.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.p.stop()

    def setUp(self):
        self.page=self.browser.new_page(viewport={"width":1440,"height":960}, reduced_motion="reduce")
        self.page.set_default_timeout(2500)
        self.client=app.test_client()
        self.cfg=deepcopy(_DEFAULTS)
        self.cfg["app"]["user_id"]="77"
        self.running=False
        self.starts=0
        self.start_requests=[]
        self.saves=[]
        self.fail_save=False
        self.external=[]
        def route(r):
            u=urlsplit(r.request.url)
            if u.hostname!="recipient.test":
                self.external.append(u.hostname)
                r.abort()
            elif u.path=="/api/config":
                if r.request.method=="POST":
                    data=r.request.post_data_json
                    if "exclude_top_value_count" in data.get("filters",{}):
                        if self.fail_save:
                            r.fulfill(status=503,json={"error":"fixture save unavailable"})
                            return
                        n=data["filters"]["exclude_top_value_count"]
                        self.cfg["filters"]["exclude_top_value_count"]=n
                        self.saves.append(n)
                    r.fulfill(json={"ok":True})
                else:
                    r.fulfill(json=self.cfg)
            elif u.path=="/api/send/start":
                self.starts+=1
                self.start_requests.append(r.request.post_data_json)
                self.running=True
                r.fulfill(json={"ok":True,"groups":0})
            elif u.path=="/api/send/stop":
                r.fulfill(json={"ok":True})  # Stopping remains locked until status confirms exit.
            elif u.path=="/api/send/status":
                r.fulfill(json={"running":self.running,"phase":"setup","trades_sent":0})
            else:
                response=self.client.open(u.path+("?" + u.query if u.query else ""),
                    method=r.request.method,data=r.request.post_data,
                    content_type=r.request.headers.get("content-type"))
                r.fulfill(status=response.status_code,body=response.data,content_type=response.content_type)
                response.close()
        self.page.route("**/*",route)
        self.page.goto("http://recipient.test/")
        self.page.evaluate("async()=>{show(4);await syncQuickSettings();}")

    def tearDown(self):
        self.page.close()

    def test_all_choices_persist_keyboard_lock_and_compact_geometry(self):
        self.page.evaluate("$('sendOptions').open=true")
        selector=self.page.locator("#recipientTopCount")
        self.assertEqual(selector.count(),1,"Compact exclusion selector is missing")
        self.assertEqual(self.page.get_by_label("Exclude richest",exact=True).count(),1)
        for n in (0,100,200,500,1000,2000):
            selector.select_option(str(n))
            self.page.evaluate("async()=>await recipientSavePromise")
        self.assertEqual(self.saves,[0,100,200,500,1000,2000])
        selector.focus()
        selector.press("Home")
        selector.press("ArrowDown")
        selector.press("Tab")
        self.page.evaluate("async()=>await recipientSavePromise")
        self.assertEqual(self.cfg["filters"]["exclude_top_value_count"],100)
        self.page.reload()
        self.page.evaluate("async()=>{show(4);await syncQuickSettings();}")
        self.assertEqual(selector.input_value(),"100")
        credit=self.page.locator("#v4").get_by_role("link",name="Data from RoUtility")
        self.assertEqual(credit.count(),1)
        self.assertEqual(credit.get_attribute("href"),"https://routility.io/")
        self.page.locator("#sendOptions summary").click()
        self.assertEqual(credit.count(),1)
        self.assertTrue(self.page.locator(".recipient-control .data-credit").is_visible())
        self.assertEqual(self.page.locator("#settingsOverlay").get_by_role("link",name="Data from RoUtility",include_hidden=True).count(),0)
        for width in (1440,375):
            self.page.set_viewport_size({"width":width,"height":960})
            self.page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
            for theme in ("light","dark"):
                self.page.evaluate("t=>document.documentElement.dataset.theme=t",theme)
                box=selector.bounding_box()
                self.assertLessEqual(box["x"]+box["width"],width)
                self.assertLessEqual(box["height"],36.01)  # Chromium subpixel rounding only.
                if os.getenv("TOP_VALUE_SCREENSHOTS"):
                    out=Path(os.environ["TOP_VALUE_SCREENSHOTS"])
                    out.mkdir(exist_ok=True)
                    self.page.screenshot(path=str(out/f"exclusions-{width}-{theme}.png"))
        self.page.evaluate("()=>{window.pendingStart=startSend();}")
        self.page.get_by_role("dialog").get_by_role("button",name="Start send",exact=True).click()
        self.page.evaluate("async()=>{await window.pendingStart;await pollSend();}")
        self.assertTrue(selector.is_disabled())
        self.page.evaluate("$('sendOptions').open=true")
        self.assertTrue(self.page.locator("#recipientTopLock").is_visible())
        lock=self.page.locator("#recipientTopLock").bounding_box()
        box=selector.bounding_box()
        self.assertGreaterEqual(lock["x"],box["x"])
        self.assertLessEqual(lock["x"]+lock["width"],box["x"]+box["width"])
        self.page.evaluate("async()=>{await stopSend();await pollSend();}")
        self.assertTrue(selector.is_disabled())
        self.running=False
        self.page.evaluate("async()=>await pollSend()")
        self.assertFalse(selector.is_disabled())
        self.assertTrue(self.page.locator("#recipientTopLock").is_hidden())
        self.assertEqual(self.external,[])

    def test_dry_run_is_agent_only_and_submits_the_existing_flag(self):
        self.assertEqual(self.page.get_by_role("checkbox",name="Dry run").count(),0)
        self.page.route("**/api/queue",lambda r:r.fulfill(json={"queue":[
            {"path":"custom","payload":{"offer":{"101":1},"require":{"202":1}}}],
            "contributions":[],"revision":1}))
        self.page.evaluate("()=>{void startSend(true)}")
        self.page.get_by_role("dialog").get_by_role("button",name="Dry run",exact=True).click()
        self.page.wait_for_function("sendRunning && !sendStarting")
        self.assertEqual(self.start_requests,[{"dry_run":True}])
        self.assertEqual(self.external,[])

    def test_failed_save_blocks_start_and_double_click_only_starts_once(self):
        self.page.evaluate("$('sendOptions').open=true")
        selector=self.page.locator("#recipientTopCount")
        self.assertEqual(selector.count(),1,"Compact exclusion selector is missing")
        self.fail_save=True
        selector.select_option("500")
        self.page.evaluate("async()=>await startSend()")
        self.assertEqual(self.starts,0)
        self.assertIn("save",self.page.locator("#sendFeedback").inner_text().lower())
        self.fail_save=False
        selector.select_option("1000")
        self.page.evaluate("()=>{window.pendingStart=Promise.all([startSend(),startSend()]);}")
        self.page.get_by_role("dialog").get_by_role("button",name="Start send",exact=True).click()
        self.page.evaluate("async()=>await window.pendingStart")
        self.assertEqual(self.starts,1)
        self.assertEqual(self.cfg["filters"]["exclude_top_value_count"],1000)

    def test_sync_during_pending_save_never_reverts_displayed_selection(self):
        result=self.page.evaluate("""async()=>{
          const original=window.fetch;
          let release, read;
          const pending=new Promise(r=>release=r);
          const readDone=new Promise(r=>read=r);
          window.fetch=async(url,opts)=>{
            if(url==='/api/config'&&opts?.method==='POST'&&JSON.parse(opts.body).filters){
              await pending;
              return new Response(JSON.stringify({ok:true}),{status:200});
            }
            if(url==='/api/config'&&!opts){
              read();
              return new Response(JSON.stringify({filters:{exclude_top_value_count:0}}),{status:200});
            }
            return original(url,opts);
          };
          $('recipientTopCount').value='500';
          const save=saveRecipientCount();
          const sync=syncQuickSettings();
          // Run all old-response continuations before releasing the save. A
          // correct implementation may instead wait for save, issuing no GET yet.
          await Promise.race([readDone,new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))]);
          await new Promise(r=>requestAnimationFrame(r));
          release();
          await Promise.all([save,sync]);
          const shown=$('recipientTopCount').value;
          window.fetch=original;
          return shown;
        }""")
        self.assertEqual(result,"500")
