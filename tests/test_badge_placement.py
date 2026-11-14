import unittest
import json
import re
import os
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = (ROOT / "webui/templates/index.html").read_text(encoding="utf-8")
BADGES = (ROOT / "webui/static/item-badges.js").read_text(encoding="utf-8")


class BadgePlacementTests(unittest.TestCase):
    def test_rendered_corners_stay_in_art_without_covering_chips_or_text(self):
        from playwright.sync_api import sync_playwright
        from tests.offline_badge_ui import app
        client = app.test_client()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                for width in (1440, 375):
                    for theme in ("dark", "light"):
                        with self.subTest(width=width, theme=theme):
                            page = browser.new_page(viewport={"width": width, "height": 1000})
                            page.set_default_timeout(3000)
                            def serve(route):
                                from urllib.parse import urlsplit
                                url = urlsplit(route.request.url)
                                if url.hostname != "badge.test":
                                    route.abort()
                                    return
                                response = client.open(
                                    url.path + ("?" + url.query if url.query else ""),
                                    method=route.request.method,
                                    data=route.request.post_data,
                                    content_type=route.request.headers.get("content-type"))
                                route.fulfill(status=response.status_code,
                                              body=response.data,
                                              content_type=response.content_type)
                                response.close()
                            page.route("**/*", serve)
                            page.goto("http://badge.test/")
                            page.evaluate("""async theme => {
                              state.userId=77; await loadInventory({force:true});
                              document.documentElement.dataset.theme=theme;
                              show(1); renderCards();
                            }""", theme)
                            for view in ("inventory", "custom", "search"):
                                if view != "inventory":
                                    page.evaluate("""view => {
                                      customFocusSide="offer"; customOffer=[]; customReq=[];
                                      $("customModal").classList.add("open");
                                      $("cPicker").style.display="block";
                                      const c={id:"101",name:"A very long fixture name",value:1200,
                                        image_url:"/static/item-badges/rare.png",
                                        badges:["projected","hyped","hoarded","rare","ultra-rare"]};
                                      $("cSearchGrid").innerHTML= view==="custom"
                                        ? customCardHTML(c,false)
                                        : searchCard(c,"void(0)",false,0,"sc_","");
                                    }""", view)
                                selector = "#downCards" if view == "inventory" else "#cSearchGrid"
                                self.assertGreater(page.locator(selector + " .badge-overlay").count(), 0, view)
                                page.locator(selector + " .item-badge img").first.wait_for(state="visible")
                                page.wait_for_function("""selector => [...document.querySelectorAll(selector+" .item-badge img")]
                                  .every(img=>img.complete&&img.naturalWidth>0)""", arg=selector)
                                problems = page.locator(selector).evaluate("""root => {
                                  const bad=[], box=e=>e.getBoundingClientRect();
                                  const overlap=(a,b)=>a.left<b.right&&b.left<a.right&&a.top<b.bottom&&b.top<a.bottom;
                                  for(const rail of root.querySelectorAll(".badge-overlay")){
                                    const card=rail.closest(".card,.invcard");
                                    const art=box(card.querySelector(".cimg,.invimg")), r=box(rail);
                                    if(r.left<art.left-1||r.right>art.right+1||r.top<art.top-1||r.bottom>art.bottom+1) bad.push("outside art");
                                    for(const badge of rail.querySelectorAll(".item-badge")){
                                      const a=box(badge), img=badge.querySelector("img");
                                      if(!img.complete||!img.naturalWidth) bad.push("missing image");
                                      if(!badge.title||!badge.getAttribute("aria-label")) bad.push("missing tooltip");
                                      for(const control of card.querySelectorAll(".cbadge,.qbadge,.cname,.invname,.invmeta,.provider-indicators")){
                                        if(overlap(a,box(control))) bad.push("overlap "+control.className);
                                      }
                                    }
                                  }
                                  return bad;
                                }""")
                                self.assertEqual(problems, [], view)
                                if os.environ.get("BADGE_SCREENSHOT_DIR"):
                                    page.screenshot(animations="disabled", path=str(Path(os.environ["BADGE_SCREENSHOT_DIR"]) /
                                                            f"trade-{view}-{width}-{theme}.png"))
                            page.close()
            finally:
                browser.close()

    def test_tooltip_copy_and_overlay_layout_are_present(self):
        self.assertIn("The RAP looks inflated, so treat it with care.", BADGES)
        self.assertIn("Lots of attention right now, so the price can swing.", BADGES)
        self.assertIn("Very few copies exist.", BADGES)
        self.assertIn("On Hold: Roblox holds limiteds for 2 days after a trade and 7 days after a catalog buy.", TEMPLATE)
        self.assertIn("badge-overlay ${prefix===", TEMPLATE)
        self.assertIn("qty>1?'bottom-left':'top-left'", TEMPLATE)
        self.assertIn('title="${labels[key][0]}\\n${labels[key][1]}"', BADGES)
        modal_hold = re.search(r"#customModal \.cbadge \{([^}]*)\}", TEMPLATE)
        self.assertIsNotNone(modal_hold)
        self.assertIn("pointer-events:auto", modal_hold.group(1))
        node = shutil.which("node")
        if node:
            output = subprocess.run(
                [node, "-e", "console.log(require(" + json.dumps(str(
                    ROOT / "webui/static/item-badges.js")) + ").render(['rare']))"],
                capture_output=True, text=True, check=True, timeout=10).stdout
            self.assertIn('aria-label="Rare: Very few copies exist."', output)
            self.assertIn('data-badge="rare"', output)


if __name__ == "__main__":
    unittest.main()
