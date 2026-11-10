"""1:1 port of the Rolimons trade card renderer."""
import io
import requests
from decimal import Decimal, InvalidOperation

_robux_icon = None
def _robux_img():
    global _robux_icon
    if _robux_icon is None:
        _robux_icon = _badge_img("robux")
    return _robux_icon

_projected_icon = None
def _projected_img():
    """Exact Rolimons item-page projected artwork, bundled for offline rendering."""
    global _projected_icon
    if _projected_icon is None:
        from PIL import Image
        import os
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            'webui', 'projected_icon.png')
        with Image.open(path) as image:
            _projected_icon = image.convert('RGBA').resize((22, 22))
    return _projected_icon


_tag_memo = {}
_badge_memo = {}
_BADGE_NAMES = {"projected", "hyped", "hoarded", "rare", "ultra-rare", "hold", "robux"}


def _badge_img(name):
    if name not in _BADGE_NAMES:
        raise ValueError(f"unsupported badge art: {name!r}")
    if name not in _badge_memo:
        from PIL import Image
        import os
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "webui", "static", "item-badges", name + ".png")
        with Image.open(path) as image:
            _badge_memo[name] = image.convert("RGBA")
    return _badge_memo[name]


def _badge_boxes(count, width=120):
    cols = max(1, (width - 12 + 6) // 30)
    return [(6 + (i % cols) * 30, 6 + (i // cols) * 30,
             30 + (i % cols) * 30, 30 + (i // cols) * 30)
            for i in range(max(0, int(count)))]


def _badge_rail_height(count, width=120):
    if count <= 0:
        return 0
    cols = max(1, (width - 12 + 6) // 30)
    rows = (int(count) + cols - 1) // cols
    return 12 + rows * 24 + (rows - 1) * 6


def _item_badges(item):
    if "badges" in item:
        names = item.get("badges")
        names = names if isinstance(names, (list, tuple)) else ()
    else:
        names = ("projected",) if item.get("is_projected") else ()
    found = set(name for name in names if isinstance(name, str) and
                name in {"projected", "hyped", "hoarded", "rare", "ultra-rare"})
    if "ultra-rare" in found:
        found.discard("rare")
    return [name for name in ("projected", "hyped", "hoarded", "rare", "ultra-rare")
            if name in found]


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



def _img_for(item_id, is_bundle=False):
    try:
        from PIL import Image
        from core import imgcache as _img
        endpoint = '/v1/bundles/thumbnails' if is_bundle else '/v1/assets'
        r = requests.get("https://thumbnails.roblox.com" + endpoint,
                         params={"bundleIds" if is_bundle else "assetIds": item_id, "size": "150x150",
                                 "format": "Png"}, timeout=8)
        url = next((d["imageUrl"] for d in r.json().get("data", [])
                    if d.get("imageUrl")), None)
        path = _img.get(url) if url else None
        if path:
            with Image.open(path) as im:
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


def _format_usd(value):
    if value is None:
        return "—"
    text = str(value)
    if not text or any(c not in "0123456789." for c in text) or text.count(".") > 1:
        return "—"
    whole, dot, fraction = text.partition(".")
    if not whole or (fraction and not fraction.isdigit()):
        return "—"
    whole = f"{int(whole):,}"
    return "$" + whole + "." + (fraction or "").ljust(2, "0") if dot else "$" + whole + ".00"


def _format_estimate(value, unit):
    if value is None:
        return "—"
    if unit == "usd":
        return _format_usd(value)
    try:
        amount = Decimal(str(value))
        if not amount.is_finite():
            return "—"
        return f"{int(amount):,}" if amount == amount.to_integral_value() else f"{amount:,.2f}"
    except (InvalidOperation, ValueError):
        return "—"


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
    item_badges = {id(item): _item_badges(item) for item in offer + request
                   if not item.get("is_tag")}
    cell, gap, pad = 120, 10, 18
    col_w = 4 * cell + 3 * gap
    hh = 46 if header else 0
    offer_robux = trade.get("offer_robux") or 0
    request_robux = trade.get("request_robux") or 0
    pricing = trade.get("pricing") or {}
    usd_addon = bool(pricing.get("usd_available")) and pricing.get("display_unit") != "usd"
    tot_h = (66 if (offer_robux or request_robux) else 44) if totals else 10
    if totals and usd_addon:
        tot_h += 18
    badge_h = max((_badge_rail_height(len(names), cell)
                   for names in item_badges.values()), default=0)
    W = pad * 2 + col_w + 40 + col_w
    H = pad + hh + 30 + cell + badge_h + tot_h + pad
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
              cw=None, robux=0, value_label="Value", value_unit="value"):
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
            target = it.get('thumbnail_id', it['id'])
            pic = _img_for(target, is_bundle=True) if it.get('is_bundle') else _img_for(target)
            if pic is None:
                raise RuntimeError(f"item art unavailable: {it['id']}")
            pic.thumbnail((cell - 12, cell - 12))
            im.paste(pic, (x + (cell - pic.width) // 2,
                           y + (cell - pic.height) // 2), pic)
            if mark and not it["is_tag"] and str(it["id"]) in match_ids:
                col = (255, 190, 60) if mark == "\u2605" else (88, 205, 105)
                d.ellipse([x + cell - 26, y + 6, x + cell - 6, y + 26], fill=(18, 19, 25))
                d.text((x + cell - 21, y + 6), mark, font=fg, fill=col)
            for name, (bx1, by1, bx2, by2) in zip(item_badges.get(id(it), []),
                                                  _badge_boxes(len(item_badges.get(id(it), [])), cell)):
                icon = _badge_img(name).resize((18, 18))
                im.paste(icon, (x + bx1 + 3, y + cell + by1 + 3), icon)
        if totals:
            nums = [_format_estimate(value, value_unit), f"{rap:,}"]
            labels = [value_label, "RAP"]
            if usd_addon:
                usd_value = pricing.get("offer_usd" if heading == "Offering" else "request_usd")
                labels.append("USD")
                nums.append(_format_usd(usd_value))
            if robux:
                nums.append(f"{robux:,}")
            labw = max(d.textlength(l, font=fl) for l in labels)
            numw = max(d.textlength(n, font=fg) for n in nums)
            bw = labw + 8 + numw
            bx = x0 + (cw - bw) / 2
            nx = bx + labw + 8
            base_rows = [(value_label, nums[0]), ("RAP", nums[1])]
            if usd_addon:
                base_rows.append(("USD", nums[2]))
            for j, (lab, num) in enumerate(base_rows):
                ly = y + cell + badge_h + 12 + j * 18
                d.text((bx + labw - d.textlength(lab, font=fl), ly), lab,
                       font=fl, fill=(150, 153, 164))
                d.text((nx, ly - 2), num, font=fg, fill=(88, 205, 105))
            if robux:
                ly = y + cell + badge_h + 12 + (3 if usd_addon else 2) * 18
                ri = _robux_img().resize((14, 14))
                im.paste(ri, (int(bx + labw - 16), ly + 1), ri)
                # The Robux amount remains the actual integer recipe amount.
                d.text((nx, ly - 2), nums[-1], font=fg, fill=(240, 240, 245))

    display_source = pricing.get("display_source", "Value")
    offer_display = pricing.get("offer_display_value", trade["offer_value"])
    request_display = pricing.get("request_display_value", trade["request_value"])
    value_unit = pricing.get("display_unit", "value")
    _side(offer, pad, "Offering", offer_display, trade["offer_rap"],
          wanted, None, totals=totals, cw=col_w, robux=offer_robux,
          value_label=display_source, value_unit=value_unit)
    _side(request, pad + col_w + 40, "Requesting", request_display,
          trade["request_rap"], inventory, None, totals=totals, cw=col_w,
          robux=request_robux, value_label=display_source, value_unit=value_unit)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()
