"""Pure item-flag resolution across the supported provider schemas."""


def badges_for(rolimons_row=None, routility_row=None):
    row = rolimons_row if isinstance(rolimons_row, (list, tuple)) else ()
    rt = routility_row if isinstance(routility_row, dict) else {}
    valid = len(row) in (9, 10)

    def positive(index):
        return valid and type(row[index]) is int and row[index] == 1

    projected = positive(7) or rt.get("projected") is True
    hyped = (len(row) == 10 and positive(8)) or rt.get("hyped") is True
    hoarded = rt.get("hoarded") is True
    rare = positive(8 if len(row) == 9 else 9) or rt.get("rare") is True
    rarity = ("ultra-rare",) if rt.get("ultra") is True else (("rare",) if rare else ())
    return tuple(key for key, enabled in (
        ("projected", projected), ("hyped", hyped), ("hoarded", hoarded)
    ) if enabled) + rarity


def build_badge_map(rolimons_details, routility_items):
    rol = {str(key): value for key, value in (rolimons_details or {}).items()}
    rt = {str(key): value for key, value in (routility_items or {}).items()}
    return {item_id: list(badges_for(rol.get(item_id), rt.get(item_id)))
            for item_id in rol.keys() | rt.keys()}
