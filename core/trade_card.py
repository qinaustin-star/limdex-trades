"""1:1 port of the Rolimons trade card renderer."""
import io, time
import requests
from PIL import Image, ImageDraw, ImageFont

def _font(sz, bold=False):
    try:
        return ImageFont.truetype(
            "C:/Windows/Fonts/segoeui" + ("b" if bold else "") + ".ttf", sz)
    except OSError:
        return ImageFont.load_default()

fb = _font(20, True); fs = _font(15); fl = _font(14); fg = _font(16, True)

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
    """Real Rolimons tag tile (tradetag{name}-420.png), memoized."""
    if name in _tag_memo:
        return _tag_memo[name]
    try:
        from PIL import Image
        url = f"https://www.rolimons.com/images/tradetag{name.lower()}-420.png"
        r = requests.get(url, timeout=8)
        im = Image.open(io.BytesIO(r.content)) if r.ok else None
        if im:
            im.load()
            im = im.convert("RGBA")
    except Exception:
        im = None
    _tag_memo[name] = im
    return im
SPECIAL_TAGS = {
    1: "Demand", 2: "Rares", 3: "Robux", 4: "Any",
    5: "Upgrade", 6: "Downgrade", 7: "Rap", 8: "Wishlist",
    9: "Projecteds", 10: "Adds",
}


def normalize_item_name(item_name):
    """Normalize item name for comparison."""
    item_name = re.sub(r"[\(\[].*?[\)\]]", "", item_name)
    item_name = re.sub(r"\d+\.?\d*\s*[kmKM]", "", item_name)
    item_name = re.sub(r"\d{1,3}(,\d{3})*", "", item_name)
    item_name = item_name.strip()
    item_name = " ".join(item_name.split())
    return item_name.lower()


def parse_item_list(text):
    """Config textarea -> normalized item set (skips blanks/comments)."""
    items = set()
    for line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        name = line.strip()
        if not name or name.startswith("#"):
            continue
        normalized = normalize_item_name(name)
        if normalized:
            items.add(normalized)
    return items


def item_in_list(item_name, item_list):
    if not item_list:
        return False
    normalized = normalize_item_name(item_name)
    return bool(normalized) and normalized in item_list


def extract_js_variable(html, variable_name):
    """Extract a JS array/object variable; tolerates trailing commas."""
    try:
        pattern = rf"var {variable_name}\s*=\s*(\[.*?\]|\{{.*?\}});"
        match = re.search(pattern, html, re.DOTALL)
        if match:
            cleaned = re.sub(r",\s*([}\]])", r"\1", match.group(1))
            return json.loads(cleaned)
    except Exception as e:
        from core import debug as _debug
        _debug.dlog("alerts", f"extract_js_variable({variable_name}) parse failed: {e}")
        return None
    return None


def _item_entry(item_id, item_details):
    if item_id in SPECIAL_TAGS:
        name = SPECIAL_TAGS.get(item_id, f"Tag_{item_id}")
        return {"name": name, "value": 0, "rap": 0, "id": item_id,
                "is_tag": True, "is_projected": False}
    info = item_details.get(str(item_id), [])
    if len(info) < 4:
        return None
    return {"name": info[0], "value": info[3] if (info[3] or 0) > 0 else info[2] or 0,
            "rap": info[2] or 0, "id": item_id, "is_tag": False,
            "is_projected": len(info) > 7 and info[7] == 1}


def process_trade_ads(trade_ads, item_details, stats=None):
    """Raw Rolimons JS arrays -> trade dicts with real requested items only.

    stats: optional dict receiving {"malformed": n} - the count of ads that
    threw during parsing, so a Rolimons schema change is visible instead of
    a silent empty list."""
    processed = []
    malformed = 0
    for ad_data in trade_ads or []:
        try:
            if len(ad_data) < 6:
                malformed += 1
                continue
            offer_items, offer_value, offer_rap = [], 0, 0
            offer_data, request_data = ad_data[4], ad_data[5]
            if offer_data and "items" in offer_data:
                for item_id in offer_data["items"][:4]:
                    entry = _item_entry(item_id, item_details or {})
                    if entry:
                        offer_items.append(entry)
                        offer_value += entry["value"]
                        offer_rap += entry["rap"]
            request_items, request_value, request_rap, request_tags = [], 0, 0, []
            if request_data:
                if "items" in request_data:
                    for item_id in request_data["items"][:4]:
                        entry = _item_entry(item_id, item_details or {})
                        if entry:
                            request_items.append(entry)
                            request_value += entry["value"]
                            request_rap += entry["rap"]
                for tag_id in request_data.get("tags", []):
                    if tag_id in SPECIAL_TAGS:
                        request_tags.append(SPECIAL_TAGS[tag_id])
            trade = {"id": ad_data[0], "timestamp": ad_data[1],
                     "player_id": ad_data[2], "player_name": ad_data[3],
                     "offer_items": offer_items, "offer_value": offer_value,
                     "offer_rap": offer_rap,
                     "offer_robux": offer_data.get("robux") if offer_data else None,
                     "request_items": request_items, "request_value": request_value,
                     "request_rap": request_rap, "request_tags": request_tags,
                     "requesting_adds": ("Adds" in request_tags or any(
                         i["is_tag"] and i["id"] == 10 for i in request_items)),
                     "scraped_at": datetime.now().isoformat()}
            if any(not item["is_tag"] for item in request_items):
                processed.append(trade)
            elif stats is not None:
                stats["tag_only"] = stats.get("tag_only", 0) + 1
        except Exception:
            malformed += 1
            continue
    if stats is not None:
        stats["malformed"] = malformed
    return processed


def get_trade_signature(trade):
    return (str(trade["player_id"]),
            tuple(sorted(item["id"] for item in trade["offer_items"])),
            tuple(sorted(item["id"] for item in trade["request_items"])),
            trade.get("offer_robux", 0) or 0)


def analyze_trade(trade, min_profit_percent):
    try:
        value_difference = trade["offer_value"] - trade["request_value"]
        rap_difference = trade["offer_rap"] - trade["request_rap"]
        robux_value = (trade["offer_robux"] or 0) * 0.7 if trade["offer_robux"] else 0
        value_difference += robux_value
        if trade["request_value"] > 0:
            profit_percentage = (value_difference / trade["request_value"]) * 100
        else:
            profit_percentage = float("inf") if value_difference > 0 else 0
        return {"value_difference": value_difference, "rap_difference": rap_difference,
                "profit_percentage": profit_percentage, "robux_value": robux_value,
                "profit": value_difference,
                "is_good_deal": profit_percentage >= min_profit_percent}
    except Exception:
        return None


def format_value(value):
    if value == 0:
        return "0"
    if value >= 1000000:
        return f"{value/1000000:.1f}m"
    if value >= 1000:
        return f"{value/1000:.1f}k"
    return str(value)


def _inventory_match(trade, inventory, require_all):
    """inventory = set of id strings (trade item ids are Rolimons ids)."""
    owned = [item for item in trade["request_items"] if not item["is_tag"]
             and str(item["id"]) in inventory]
    if require_all:
        real = [item for item in trade["request_items"] if not item["is_tag"]]
        return bool(inventory) and len(owned) == len(real) and bool(real)
    return bool(owned)


def _filters_normalize(raw):
    """config value_filters -> {id_str: (min|None, max|None)}; drops malformed."""
    def _num(x):
        if x is None or (isinstance(x, str) and not x.strip()):
            return None
        if isinstance(x, bool):
            raise ValueError
        x = float(x)
        if not math.isfinite(x) or x < 0:
            raise ValueError
        return x
    out = {}
    for k, v in (raw.items() if isinstance(raw, dict) else ()):
        if not isinstance(v, dict):
            continue
        try:
            lo, hi = _num(v.get("min")), _num(v.get("max"))
        except (TypeError, ValueError, OverflowError):
            continue
        if (lo is None and hi is None) or (lo is not None and hi is not None
                                         and lo > hi):
            continue
        out[str(k)] = (lo, hi)
    return out


def _range_ok(trade, inventory, wanted, filters):
    """Per-item value-range gate. filters = {id_str: (min|None, max|None)}.

    A single filtered item in the trade checks the total on the opposite
    side: a filtered *wanted* item being offered means their request_value
    must be in range; a filtered *inventory* item being requested means their
    offer_value must be in range. Two or more filtered items anywhere in the
    trade bypass the gate entirely."""
    if not filters:
        return True
    offer_ids = {str(i["id"]) for i in trade["offer_items"] if not i["is_tag"]}
    request_ids = {str(i["id"]) for i in trade["request_items"] if not i["is_tag"]}
    present = (offer_ids | request_ids) & set(filters) & (inventory | wanted)
    if len(present) != 1:
        return True
    fid = next(iter(present))
    lo, hi = filters[fid]
    totals = []
    if fid in offer_ids and fid in wanted:
        totals.append(trade["request_value"])
    if fid in request_ids and fid in inventory:
        totals.append(trade["offer_value"])
    return all((lo is None or t >= lo) and (hi is None or t <= hi)
               for t in totals)


def _side_ratio_ok(trade, inventory, wanted, max_side_ratio):
    # adds cap: checked side total can't exceed N% of the matched item(s)
    if not max_side_ratio or max_side_ratio <= 0:
        return True
    wv = sum(i["value"] for i in trade["offer_items"]
             if not i["is_tag"] and str(i["id"]) in wanted)
    iv = sum(i["value"] for i in trade["request_items"]
             if not i["is_tag"] and str(i["id"]) in inventory)
    return not ((wv and trade["request_value"] > wv * max_side_ratio / 100) or
                (iv and trade["offer_value"] > iv * max_side_ratio / 100))


def should_alert_trade(trade, inventory, wanted, require_all, avoid_projected,
                       filters=None, include_requesting_adds=True,
                       max_side_ratio=0):
    if not include_requesting_adds and trade.get("requesting_adds"):
        return False
    if avoid_projected and any(item.get("is_projected") for item in trade["offer_items"]):
        return False
    if not inventory and not wanted:
        return True
    if not (_inventory_match(trade, inventory, require_all) or any(
            not item["is_tag"] and str(item["id"]) in wanted
            for item in trade["offer_items"])):
        return False
    return (_range_ok(trade, inventory, wanted, filters)
            and _side_ratio_ok(trade, inventory, wanted, max_side_ratio))


def create_discord_embed(trade, analysis, inventory, wanted, require_all,
                         min_profit_percent, avoid_projected):
    value_diff = analysis["value_difference"]
    rap_diff = analysis["rap_difference"]
    profit_str = f"+{analysis['profit_percentage']:.1f}%"
    main_item = next((i["name"] for i in trade["offer_items"] if not i["is_tag"]),
                     trade["offer_items"][0]["name"] if trade["offer_items"] else "No items")
    main_item_id = next((i["id"] for i in trade["offer_items"] if not i["is_tag"]),
                        None)
    inventory_match = bool(inventory) and _inventory_match(trade, inventory, require_all)
    wanted_match = bool(wanted) and any(
        not i["is_tag"] and str(i["id"]) in wanted for i in trade["offer_items"])
    if inventory_match and wanted_match:
        title = f"🎯💰 Good Deal {profit_str} with {main_item} by {trade['player_name']}"
    elif inventory_match:
        title = f"💰 Good Deal {profit_str} with {main_item} by {trade['player_name']}"
    elif wanted_match:
        title = f"🎯 Good Deal {profit_str} with {main_item} by {trade['player_name']}"
    else:
        title = f"Good Deal {profit_str} with {main_item} by {trade['player_name']}"
    offered = ""
    for item in trade["offer_items"][:4]:
        if item["is_tag"]:
            offered += f"{item['name']}\n"
        else:
            prefix = ("\U0001f3af " if str(item["id"]) in wanted
                      else "\u26a0\ufe0f " if item.get("is_projected") else "")
            offered += f"{prefix}{item['name']} ({format_value(item['value'])})\n"
    if trade["offer_robux"]:
        offered += f"Robux ({format_value(int(trade['offer_robux'] * 0.7))} after tax)\n"
    requested = ""
    for item in trade["request_items"][:4]:
        if item["is_tag"]:
            requested += f"{item['name']}\n"
        else:
            mark = "\u2705 " if str(item["id"]) in inventory else ""
            requested += f"{mark}{item['name']} ({format_value(item['value'])})\n"
    if trade["request_tags"]:
        requested += f"\nTags: {', '.join(trade['request_tags'])}"
    projected = any(item.get("is_projected") for item in trade["offer_items"])
    fields = [
        {"name": "Item", "value": main_item, "inline": True},
        {"name": "Value Difference",
         "value": f"+{format_value(value_diff)}" if value_diff >= 0 else format_value(value_diff),
         "inline": True},
        {"name": "RAP Difference",
         "value": f"+{format_value(rap_diff)}" if rap_diff >= 0 else format_value(rap_diff),
         "inline": True},
        {"name": "Profit %", "value": profit_str, "inline": True},
        {"name": "Offered", "value": offered or "Nothing", "inline": True},
        {"name": "Requested", "value": requested or "Nothing", "inline": True},
        {"name": "Match Type",
         "value": " | ".join(([("✅ Inventory Match" if inventory_match else "")] +
                              [("🎯 Wanted Item Offered" if wanted_match else "")] +
                              [("📋 No Filters (showing all)" if not inventory_match and not wanted_match and not inventory and not wanted else "")]) or ["None"]),
         "inline": False},
        {"name": "Trade* Total Value",
         "value": (f"Offered: {format_value(trade['offer_value'] + (trade['offer_robux'] * 0.7 if trade['offer_robux'] else 0))}\n"
                   f"Requested: {format_value(trade['request_value'])}"),
         "inline": False},
    ]
    if trade["request_tags"]:
        fields.append({"name": "Tags", "value": ", ".join(trade["request_tags"]),
                       "inline": False})
    if projected and not avoid_projected:
        fields.append({"name": "⚠️ Warning",
                       "value": "This trade contains projected items in the offer (value may drop)",
                       "inline": False})
    thumbnail = "https://www.rolimons.com/favicon.ico"
    if main_item_id:
        try:
            from core import thumbs as _thumbs
            thumbs = _thumbs.fetch_thumbnails([main_item_id])
            if thumbs:
                thumbnail = thumbs[str(main_item_id)]
        except Exception:
            pass
    return {"title": title, "color": 16753920 if projected and not avoid_projected else 65280,
            "fields": fields,
            "footer": {"text": f"Rolimon Trade Bot • min +{min_profit_percent}% • {datetime.now():%Y-%m-%d %H:%M:%S}"},
            "thumbnail": {"url": thumbnail}}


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
    """Rolimons trade-ad card -> PNG bytes (mirrors rolimons.com/trades)."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        fb = ImageFont.truetype("segoeuib.ttf", 16)
        fl = ImageFont.truetype("segoeui.ttf", 12)
        fs = ImageFont.truetype("segoeui.ttf", 11)
        fg = ImageFont.truetype("segoeuib.ttf", 14)
    except OSError:
        fb = fl = fs = fg = ImageFont.load_default()
    cell, gap, pad = 120, 10, 18
    n = max(4, len(trade["offer_items"]) + (1 if trade.get("offer_robux") else 0))
    n2 = max(4, len(trade["request_items"]))
    col_w = n * cell + (n - 1) * gap
    col_w2 = n2 * cell + (n2 - 1) * gap
    hh = 46 if header else 0
    tot_h = (66 if trade.get("offer_robux") else 44) if totals else 10
    W = pad * 2 + col_w + col_w2 + 40
    H = pad + hh + 30 + cell + tot_h + pad
    im = Image.new("RGB", (W, H), (28, 30, 38))
    d = ImageDraw.Draw(im)
    if header:
        av = _avatar_for(trade.get("player_id"))
        if av:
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
        shown = items
        for i in range(max(4, len(shown))):
            x, y = x0 + i * (cell + gap), pad + hh + 34
            d.rounded_rectangle([x, y, x + cell, y + cell], radius=10, fill=(38, 41, 51))
            if i >= len(shown):
                continue
            it = shown[i]
            if it["is_tag"]:
                pic = _tag_img(str(it["name"]))
                robux = it.get("robux_amt")
                if pic:
                    if robux:
                        pic.thumbnail((cell - 6, cell - 34))
                        im.paste(pic, (x + (cell - pic.width) // 2,
                                       y + 8), pic)
                    else:
                        pic.thumbnail((cell - 6, cell - 6))
                        im.paste(pic, (x + (cell - pic.width) // 2,
                                       y + (cell - pic.height) // 2), pic)
                else:
                    d.text((x + 8, y + cell // 2 - 6), str(it["name"])[:12],
                           font=fl, fill=(185, 189, 200))
                if robux:
                    amt = f"R$ {robux:,}"
                    tw = d.textlength(amt, font=fs)
                    d.text((x + (cell - tw) / 2, y + cell - 26), amt,
                           font=fs, fill=(88, 205, 105))
                continue
            pic = _img_for(it["id"])
            if pic:
                pic.thumbnail((cell - 12, cell - 12))
                im.paste(pic, (x + (cell - pic.width) // 2,
                               y + (cell - pic.height) // 2), pic)
            else:
                d.text((x + 8, y + cell // 2 - 6), str(it["name"])[:12],
                       font=fl, fill=(185, 189, 200))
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

    _side(trade["offer_items"], pad, "Offering",
          trade["offer_value"], trade["offer_rap"], wanted, None,
          robux=trade.get("offer_robux") or 0)
    have_tags = {i["name"] for i in trade["request_items"] if i["is_tag"]}
    req_cells = trade["request_items"] + [
        {"name": t, "id": 0, "is_tag": True, "is_projected": False,
         "value": 0, "rap": 0} for t in trade.get("request_tags", [])
        if t not in have_tags]
    _side(req_cells, pad + col_w + 40, "Requesting",
          trade["request_value"], trade["request_rap"], inventory, None)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()




