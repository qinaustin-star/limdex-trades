"""1:1 port of the Rolimons trade card renderer."""
import io
import requests

_robux_icon = None
def _robux_img():
    global _robux_icon
    if _robux_icon is None:
        from PIL import Image
        import os
        p = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "webui", "robux_icon.png")
        _robux_icon = Image.open(p).convert("RGBA")
    return _robux_icon

_tag_memo = {}
def _tag_img(name):
    """Real Rolimons tag tile (tradetag{name}-420.png), memoized on success
    only - a failed fetch retries on the next render instead of sticking."""
    if name in _tag_memo:
        return _tag_memo[name]
    im = None
    try:
        from PIL import Image
        url = f"https://www.rolimons.com/images/tradetag{name.lower()}-420.png"
        r = requests.get(url, timeout=8)
        if r.ok:
            im = Image.open(io.BytesIO(r.content))
            im.load()
            im = im.convert("RGBA")
    except Exception:
        return None
    if im is not None:
        _tag_memo[name] = im
    return im



def _img_for(item_id):
    try:
        from PIL import Image
        from core import imgcache as _img
        r = requests.get("https://thumbnails.roblox.com/v1/assets",
                         params={"assetIds": item_id, "size": "150x150",
                                 "format": "Png"}, timeout=8)
        url = next((d["imageUrl"] for d in r.json().get("data", [])
                    if d.get("imageUrl")), None)
        path = _img.get(url) if url else None
        if path:
            im = Image.open(path); im.load()
            return im.convert("RGBA")
    except Exception:
        return None


def _avatar_for(player_id):
    try:
        r = requests.get("https://thumbnails.roblox.com/v1/users/avatar-headshot",
                         params={"userIds": player_id, "size": "48x48",
                                 "format": "Png", "isCircular": "false"}, timeout=8)
        url = (r.json().get("data") or [{}])[0].get("imageUrl")
        from PIL import Image
        from core import imgcache as _img
        path = _img.get(url) if url else None
        if path:
            im = Image.open(path); im.load()
            return im.convert("RGBA")
    except Exception:
        return None


def render_trade_card(trade, wanted=(), inventory=(), totals=True,
                      header=True, badge="", match=""):
    """Rolimons trade-ad card -> PNG bytes (mirrors rolimons.com/trades).

    Fixed 4 cells per side - items and tags share the grid, numeric Robux is
    a totals row under its own side, never a tile. Missing required art
    (item, tag, or avatar for a real player) aborts the render: callers log
    and skip rather than post a degraded name-only card."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        fb = ImageFont.truetype("segoeuib.ttf", 16)
        fl = ImageFont.truetype("segoeui.ttf", 12)
        fg = ImageFont.truetype("segoeuib.ttf", 14)
    except OSError:
        fb = fl = fg = ImageFont.load_default()
    offer = trade["offer_items"]
    seen = {str(i["name"]).lower() for i in trade["request_items"] if i["is_tag"]}
    request = list(trade["request_items"])
    for t in trade.get("request_tags", []):
        if str(t).lower() in seen:
            continue
        seen.add(str(t).lower())
        request.append({"name": t, "id": 0, "is_tag": True,
                        "is_projected": False, "value": 0, "rap": 0})
    if len(offer) > 4 or len(request) > 4:
        raise ValueError("trade card is limited to 4 cells per side")
    cell, gap, pad = 120, 10, 18
    col_w = 4 * cell + 3 * gap
    hh = 46 if header else 0
    offer_robux = trade.get("offer_robux") or 0
    request_robux = trade.get("request_robux") or 0
    tot_h = (66 if (offer_robux or request_robux) else 44) if totals else 10
    W = pad * 2 + col_w + 40 + col_w
    H = pad + hh + 30 + cell + tot_h + pad
    im = Image.new("RGB", (W, H), (28, 30, 38))
    d = ImageDraw.Draw(im)
    if header:
        pid = trade.get("player_id") or 0
        if pid:
            av = _avatar_for(pid)
            if av is None:
                raise RuntimeError(f"avatar art unavailable for player {pid}")
            av = av.resize((38, 38))
            im.paste(av, (pad, pad), av)
        d.text((pad + 48, pad + 2), str(trade["player_name"]),
               font=fb, fill=(240, 240, 245))

    if badge:
        bw = d.textlength(badge, font=fb)
        d.text((W - pad - bw, pad + 10), badge, font=fb, fill=(88, 205, 105))

    def _side(items, x0, heading, value, rap, match_ids=(), mark=None, totals=True,
              cw=None, robux=0):
        cw = cw or col_w
        d.text((x0 + (cw - d.textlength(heading, font=fb)) / 2, pad + hh + 4),
               heading, font=fb, fill=(232, 234, 240))
        for i in range(4):
            x, y = x0 + i * (cell + gap), pad + hh + 34
            d.rounded_rectangle([x, y, x + cell, y + cell], radius=10, fill=(38, 41, 51))
            if i >= len(items):
                continue
            it = items[i]
            if it["is_tag"]:
                pic = _tag_img(str(it["name"]))
                if pic is None:
                    raise RuntimeError(f"tag art unavailable: {it['name']}")
                pic = pic.copy()  # never mutate the memoized tile
                pic.thumbnail((cell - 6, cell - 6))
                im.paste(pic, (x + (cell - pic.width) // 2,
                               y + (cell - pic.height) // 2), pic)
                continue
            pic = _img_for(it["id"])
            if pic is None:
                raise RuntimeError(f"item art unavailable: {it['id']}")
            pic.thumbnail((cell - 12, cell - 12))
            im.paste(pic, (x + (cell - pic.width) // 2,
                           y + (cell - pic.height) // 2), pic)
            if mark and not it["is_tag"] and str(it["id"]) in match_ids:
                col = (255, 190, 60) if mark == "\u2605" else (88, 205, 105)
                d.ellipse([x + cell - 26, y + 6, x + cell - 6, y + 26], fill=(18, 19, 25))
                d.text((x + cell - 21, y + 6), mark, font=fg, fill=col)
        if totals:
            nums = [f"{value:,}", f"{rap:,}"]
            if robux:
                nums.append(f"{robux:,}")
            labw = max(d.textlength(l, font=fl) for l in ("Value", "RAP"))
            numw = max(d.textlength(n, font=fg) for n in nums)
            bw = labw + 8 + numw
            bx = x0 + (cw - bw) / 2
            nx = bx + labw + 8
            for j, (lab, num) in enumerate(
                    [("Value", nums[0]), ("RAP", nums[1])]):
                ly = y + cell + 12 + j * 18
                d.text((bx + labw - d.textlength(lab, font=fl), ly), lab,
                       font=fl, fill=(150, 153, 164))
                d.text((nx, ly - 2), num, font=fg, fill=(88, 205, 105))
            if robux:
                ly = y + cell + 12 + 2 * 18
                ri = _robux_img().resize((14, 14))
                im.paste(ri, (int(bx + labw - 16), ly + 1), ri)
                d.text((nx, ly - 2), nums[2], font=fg, fill=(240, 240, 245))

    _side(offer, pad, "Offering", trade["offer_value"], trade["offer_rap"],
          wanted, None, totals=totals, cw=col_w, robux=offer_robux)
    _side(request, pad + col_w + 40, "Requesting", trade["request_value"],
          trade["request_rap"], inventory, None, totals=totals, cw=col_w,
          robux=request_robux)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()
