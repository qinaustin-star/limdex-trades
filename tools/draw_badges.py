"""Draw the original Limdex glyphs with Pillow, without fonts or network data.

Run from either desktop checkout with its pinned build environment.
Coordinates refer to a 64-unit square. The transparent safe margin keeps
badge outlines clear of the item-card edge even at small display sizes.
"""
from pathlib import Path

from PIL import Image, ImageDraw

WEB = Path(__file__).resolve().parents[1] / "webui"
STATIC = WEB / "static"
INK = "#14233b"


def glyph(name, size=64):
    scale = 8
    image = Image.new("RGBA", (64 * scale, 64 * scale))
    draw = ImageDraw.Draw(image)

    def points(coords):
        return [n * scale for n in coords]

    def shape(coords, color, width=3):
        draw.polygon(points(coords), fill=color, outline=INK if width else None, width=width * scale)

    def disk(box, color, width=0):
        draw.ellipse(points(box), fill=color, outline=INK if width else None, width=width * scale)

    def line(coords, width, color=INK):
        draw.line(points(coords), fill=color, width=width * scale, joint="curve")

    if name == "projected":
        # A stop sign. Cut the exclamation out of both the face and its inset.
        shape((21, 4, 43, 4, 60, 21, 60, 43, 43, 60, 21, 60, 4, 43, 4, 21), "#ffb327")
        draw.rounded_rectangle(points((24, 12, 40, 39)), radius=5*scale, fill=INK)
        disk((24, 37, 40, 53), INK)
        draw.rounded_rectangle(points((27, 15, 37, 36)), radius=3*scale, fill=(0, 0, 0, 0))
        disk((27, 40, 37, 50), (0, 0, 0, 0))
    elif name == "hyped":
        shape((26, 4, 53, 4, 39, 24, 59, 24, 15, 61, 23, 38, 5, 38), "#ff678f")
    elif name == "hoarded":
        for y, color in ((24, "#8460d9"), (14, "#ac85ff"), (4, "#ceb4ff")):
            shape((4, y+12, 32, y, 60, y+12, 60, y+21, 32, y+34, 4, y+21), color)
            line((6, y+13, 32, y+24, 58, y+13), 3)
    elif name in ("rare", "ultra-rare"):
        ultra = name == "ultra-rare"
        shape((32, 2, 60, 32, 32, 62, 4, 32), "#ffce36" if ultra else "#4cc6ff")
        if ultra:
            shape((32, 12, 38, 25, 51, 32, 38, 39, 32, 52, 26, 39, 13, 32, 26, 25), INK, 0)
            disk((28, 28, 36, 36), "#fff5b4")
        else:
            shape((32, 17, 45, 32, 32, 47, 19, 32), INK, 0)
    elif name == "hold":
        disk((4, 4, 60, 60), "#c9d6e7", 4)
        line((32, 14, 32, 33, 46, 41), 7)
    elif name == "robux":
        disk((3, 3, 61, 61), "#66e7a5", 4)
        line((22, 50, 22, 17, 37, 17, 43, 22, 43, 29, 37, 34, 22, 34), 7)
        line((33, 34, 45, 50), 7)
    elif name == "utility":
        # The letters RU identify the selected data source.
        draw.rounded_rectangle(points((1, 5, 63, 59)), radius=10*scale, fill="#633ace")
        line((10, 49, 10, 18, 22, 18, 27, 22, 27, 29, 22, 34, 10, 34), 6, "white")
        line((18, 34, 28, 49), 6, "white")
        line((37, 15, 37, 42, 42, 47, 49, 47, 54, 42, 54, 15), 6, "white")
    else:
        raise ValueError(name)
    return image.resize((size, size), Image.Resampling.BOX)


def main():
    for name in ("projected", "hyped", "hoarded", "rare", "ultra-rare", "hold", "robux"):
        glyph(name).save(STATIC / "item-badges" / f"{name}.png")
    for target in (WEB, STATIC):
        glyph("robux", 128).save(target / "robux_icon.png")
    glyph("projected", 128).save(WEB / "projected_icon.png")
    glyph("utility").save(STATIC / "routility.png")


if __name__ == "__main__":
    main()
