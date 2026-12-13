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
    def test_selected_custom_slot_keeps_badges_in_art_and_hold_in_its_corner(self):
        source = TEMPLATE
        renderer = re.search(r"function customSlotHTML\(id, side, idx\)\{.*?\n\}", source, re.S).group(0)
        script = f"""
const ItemBadges={{render:()=>'<span class="item-badges"><span class="item-badge" title="Rare"></span></span>'}};
const itemBadgesFor=()=>['rare'];
const customEntry=()=>({{name:'Fixture face',image_url:'fixture.png'}});
const customHeldCount=()=>2, holdIcon='<img class="hold-icon">';
const esc=x=>String(x), img=x=>x;
{renderer}
console.log(customSlotHTML('1','offer',0));
"""
        result = subprocess.run(["node", "-e", script], capture_output=True,
                                text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        markup = result.stdout
        art = re.search(r"<div class=\"slot-art\">(.*?)</div>", markup).group(1)
        self.assertIn("badge-overlay top-left", art)
        self.assertIn('class="cbadge hold"', markup)

    def test_quantity_and_hold_chips_share_type_scale_and_padding(self):
        source = TEMPLATE
        cbadge = re.search(r"(?m)^\s*\.cbadge \{([^}]*)\}", source).group(1)
        qbadge = re.search(r"(?m)^\s*\.qbadge \{([^}]*)\}", source).group(1)
        for prop in ("font-size", "line-height", "font-family", "padding", "color"):
            self.assertEqual(
                re.search(rf"{prop}\s*:\s*([^;]+)", qbadge).group(1),
                re.search(rf"{prop}\s*:\s*([^;]+)", cbadge).group(1),
                prop)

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
                                if view == "inventory":
                                    badges = page.locator("#downCards .badge-overlay").first
                                    self.assertTrue(badges.is_visible())
                                    self.assertEqual(badges.inner_text(), "")
                                    self.assertEqual(badges.locator(".item-badge").count(), 4)
                                    for badge in badges.locator(".item-badge").all():
                                        self.assertTrue(badge.get_attribute("title"))
                                        self.assertTrue(badge.get_attribute("aria-label"))
                                    self.assertTrue(badges.evaluate("el => el.scrollHeight <= el.clientHeight + 1"))
                                    continue
                                self.assertGreater(page.locator(selector + " .picker-badges").count(), 0, view)
                                page.locator(selector + " .item-badge img").first.wait_for(state="visible")
                                page.wait_for_function("""selector => [...document.querySelectorAll(selector+" .item-badge img")]
                                  .every(img=>img.complete&&img.naturalWidth>0)""", arg=selector)
                                problems = page.locator(selector).evaluate("""root => {
                                  const bad=[], box=e=>e.getBoundingClientRect();
                                  const overlap=(a,b)=>a.left<b.right&&b.left<a.right&&a.top<b.bottom&&b.top<a.bottom;
                                  for(const rail of root.querySelectorAll(".picker-badges")){
                                    const card=rail.closest(".card,.invcard");
                                    const art=box(card), r=box(rail);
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
                            page.evaluate("""() => {
                              customCache["101"]={...state.inv.find(x=>String(x.asset_id)==="101"),id:"101"};
                              $("cOfferSlots").innerHTML=customSlotHTML("101","offer",0);
                              $("cReqSlots").innerHTML=customSlotHTML("101","request",0);
                            }""")
                            self.assertEqual(page.locator("#cOfferSlots .slot-art .badge-overlay").count(), 1)
                            self.assertEqual(page.locator("#cOfferSlots .slot-art .cbadge.hold").count(), 1)
                            self.assertEqual(page.locator("#cReqSlots .slot-art .cbadge.hold").count(), 0)
                            self.assertEqual(page.locator("#cOfferSlots .slot-art .badge-overlay img").count(), 4)
                            geometry = page.locator("#cOfferSlots .slot-art").evaluate("""art => {
                              const box=e=>e.getBoundingClientRect(), artBox=box(art);
                              const badges=[...art.querySelectorAll(".item-badge")].map(box);
                              const hold=box(art.querySelector(".cbadge.hold"));
                              return {inside:badges.every(b=>b.left>=artBox.left&&b.top>=artBox.top&&b.right<=artBox.right&&b.bottom<=artBox.bottom),
                                separate:badges.every(b=>b.right<=hold.left||b.left>=hold.right||b.bottom<=hold.top||b.top>=hold.bottom),
                                title:art.querySelector(".cbadge.hold").title};
                            }""")
                            self.assertTrue(geometry["inside"])
                            self.assertTrue(geometry["separate"])
                            self.assertIn("Roblox holds limiteds", geometry["title"])
                            page.evaluate("""() => {
                              const c={id:"101",name:"Fixture face",value:1200,rap:1000,
                                image_url:"/static/item-badges/rare.png",
                                badges:["projected","hyped","hoarded","rare"]};
                              $("cSearchGrid").innerHTML=searchCard(c,"void(0)",false,2,"cc_",
                                '<div class="cbadge hold">1x<img class="hold-icon"></div>');
                            }""")
                            chip_metrics = page.locator("#cSearchGrid .qbadge").evaluate("""q => {
                              const a=getComputedStyle(q), h=getComputedStyle(q.parentElement.querySelector(".cbadge.hold"));
                              return ["fontSize","lineHeight","fontFamily","padding"].map(k=>[a[k],h[k]]);
                            }""")
                            self.assertTrue(all(a==b for a,b in chip_metrics), chip_metrics)
                            page.close()
            finally:
                browser.close()

    def test_tooltip_copy_and_overlay_layout_are_present(self):
        self.assertIn("The RAP looks inflated, so treat it with care.", BADGES)
        self.assertIn("Lots of attention right now, so the price can swing.", BADGES)
        self.assertIn("Very few copies exist.", BADGES)
        self.assertIn("On Hold: Roblox holds limiteds for 2 days after a trade and 7 days after a catalog buy.", TEMPLATE)
        self.assertIn("picker-badges", TEMPLATE)
        self.assertIn("invcard > .qbadge{left:6px;right:auto", TEMPLATE)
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
