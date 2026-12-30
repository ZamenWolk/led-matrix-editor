"""Generate the bundled 16x16 weather icons (one PNG per Home Assistant weather state).

The icons are hand-drawn pixel grids (see ART below). Every part is one flat "role" colour (sun, cloud,
rain, ...), with no anti-aliasing, so the editor can recolour each part independently.

    python tools/make_weather_icons.py            # writes the PNGs
    python tools/make_weather_icons.py --sheet X  # also writes a magnified contact sheet to X
"""

import sys
import types
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).parent.parent
pkg = types.ModuleType("lp")
pkg.__path__ = [str(ROOT / "custom_components" / "led_playlist")]
sys.modules["lp"] = pkg
from lp.images import WEATHER_ROLES, hex_to_rgb  # noqa: E402

N = 16
OUT = ROOT / "custom_components" / "led_playlist" / "icons" / "weather"

# one letter per role colour; "." is transparent
LEGEND = {"S": "sun", "C": "cloud", "R": "rain", "W": "snow", "B": "bolt", "M": "moon", "N": "wind", "A": "alert"}

# ------------------------------------------------------------------ parts (any size <= 16x16)
CLOUD = [  # 16 x 8, two bumps
    ".......CCCC.....",
    "......CCCCCC....",
    "..CCC.CCCCCCC...",
    ".CCCCCCCCCCCCCC.",
    "CCCCCCCCCCCCCCCC",
    "CCCCCCCCCCCCCCCC",
    ".CCCCCCCCCCCCCC.",
    "..CCCCCCCCCCCC..",
]
CLOUD_SMALL = [  # 12 x 6
    "....CCCC....",
    "..CCCCCCCC..",
    ".CCCCCCCCCC.",
    "CCCCCCCCCCCC",
    "CCCCCCCCCCCC",
    ".CCCCCCCCCC.",
]
SUN = [  # 14 x 14: round disc (8 px) with 8 rays
    "......SS......",
    ".S....SS....S.",
    "..S........S..",
    ".....SSSS.....",
    "....SSSSSS....",
    "...SSSSSSSS...",
    "SS.SSSSSSSS.SS",
    "SS.SSSSSSSS.SS",
    "...SSSSSSSS...",
    "....SSSSSS....",
    ".....SSSS.....",
    "..S........S..",
    ".S....SS....S.",
    "......SS......",
]
SUN_SMALL = [  # 10 x 8, for partly cloudy
    "....SS....",
    ".S.SSSS.S.",
    "..SSSSSS..",
    ".SSSSSSSS.",
    ".SSSSSSSS.",
    "..SSSSSS..",
    ".S.SSSS.S.",
    "....SS....",
]
BOLT = [  # 6 x 7
    "....BB",
    "...BB.",
    "..BB..",
    ".BBBBB",
    "...BB.",
    "..BB..",
    ".B....",
]
FLAKE = [".W.", "WWW", ".W."]
DROP = ["R", "R"]


def blank() -> list[list[str]]:
    return [["."] * N for _ in range(N)]


def inked(part, x, y):
    """(x, y, letter) of every opaque pixel of ``part`` placed at (x, y)."""
    for j, row in enumerate(part):
        for i, ch in enumerate(row):
            if ch != ".":
                yield x + i, y + j, ch


def plot(canvas, x, y, ch):
    if 0 <= x < N and 0 <= y < N:
        canvas[y][x] = ch


def put(canvas, part, x, y, halo=False):
    """Draw ``part`` at (x, y). With halo, first clear a 1 px ring around it so it reads as in front."""
    if halo:
        for px, py, _ in inked(part, x, y):
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)):
                plot(canvas, px + dx, py + dy, ".")
    for px, py, ch in inked(part, x, y):
        plot(canvas, px, py, ch)
    return canvas


def drops(canvas, spots, length=2):
    for x, y in spots:
        for k in range(length):
            put(canvas, ["R"], x, y + k)


def lines(canvas, specs, ch="C"):
    for x0, x1, y in specs:
        for x in range(x0, x1 + 1):
            canvas[y][x] = ch


def rows(canvas):
    return ["".join(r) for r in canvas]


def moon():
    c = blank()
    cx, cy, r1 = 7.0, 8.0, 6.3
    cx2, cy2, r2 = 10.2, 6.2, 5.4
    for y in range(N):
        for x in range(N):
            d1 = (x - cx) ** 2 + (y - cy) ** 2
            d2 = (x - cx2) ** 2 + (y - cy2) ** 2
            if d1 <= r1 * r1 and d2 > r2 * r2:
                c[y][x] = "M"
    put(c, [".M.", "MMM", ".M."], 11, 2)  # one proper star
    c[11][13] = "M"
    return rows(c)


def alert():
    c = blank()
    widths = [2, 2, 4, 4, 6, 6, 8, 8, 10, 10, 12, 12, 14, 14]
    for k, w in enumerate(widths):
        y = 1 + k
        x0 = 8 - w // 2
        for x in range(x0, x0 + w):
            c[y][x] = "A"
    for y in (5, 6, 7, 8, 9):  # the "!" is cut out of the triangle
        c[y][7] = c[y][8] = "."
    for y in (11, 12):
        c[y][7] = c[y][8] = "."
    return rows(c)


def unknown():
    c = blank()
    part = [
        "..CCCCCC..",
        ".CCCCCCCC.",
        "CC......CC",
        "CC......CC",
        "........CC",
        ".......CC.",
        "......CC..",
        ".....CC...",
        ".....CC...",
        "..........",
        ".....CC...",
        ".....CC...",
    ]
    put(c, part, 3, 2)
    return rows(c)


def streak(c, y, x0, x1, up=True):
    """A horizontal wind line from x0 to x1 that ends in a small curl (up or down)."""
    for x in range(x0, x1 + 1):
        c[y][x] = "N"
    d = -1 if up else 1
    for x, yy in ((x1 + 1, y), (x1 + 2, y), (x1 + 3, y + d), (x1 + 3, y + 2 * d), (x1 + 2, y + 3 * d),
                  (x1 + 1, y + 3 * d), (x1, y + 2 * d)):
        if 0 <= x < N and 0 <= yy < N:
            c[yy][x] = "N"


def windy():
    c = blank()
    streak(c, 5, 1, 9, up=True)
    lines(c, [(3, 13, 8)], "N")
    streak(c, 11, 2, 8, up=False)
    return rows(c)


def art() -> dict[str, list[str]]:
    a: dict[str, list[str]] = {}

    c = blank(); put(c, SUN, 1, 1)
    a["sunny"] = rows(c)

    a["clear-night"] = moon()

    c = blank(); put(c, SUN_SMALL, 0, 0); put(c, CLOUD, 0, 7, halo=True)
    a["partlycloudy"] = rows(c)

    c = blank(); put(c, CLOUD_SMALL, 4, 0); put(c, CLOUD, 0, 6, halo=True)
    a["cloudy"] = rows(c)

    c = blank(); put(c, CLOUD, 0, 1); drops(c, [(3, 10), (7, 11), (11, 10)])
    a["rainy"] = rows(c)

    c = blank(); put(c, CLOUD, 0, 0)
    drops(c, [(2, 9), (5, 10), (8, 9), (11, 10), (14, 9)], 3)
    drops(c, [(3, 13)], 2); drops(c, [(9, 13), (12, 13)], 2)
    a["pouring"] = rows(c)

    c = blank(); put(c, CLOUD, 0, 1); put(c, BOLT, 5, 8)
    a["lightning"] = rows(c)

    c = blank(); put(c, CLOUD, 0, 0); put(c, BOLT, 5, 7); drops(c, [(2, 10), (13, 10)], 3)
    a["lightning-rainy"] = rows(c)

    c = blank(); put(c, CLOUD, 0, 0)
    put(c, FLAKE, 1, 9); put(c, FLAKE, 7, 10); put(c, FLAKE, 12, 9)
    a["snowy"] = rows(c)

    c = blank(); put(c, CLOUD, 0, 0)
    put(c, FLAKE, 1, 9); put(c, FLAKE, 11, 9); drops(c, [(7, 9), (6, 12), (9, 12)], 2)
    a["snowy-rainy"] = rows(c)

    c = blank(); put(c, CLOUD, 0, 0)
    for x, y in ((2, 9), (3, 9), (2, 10), (3, 10), (7, 11), (8, 11), (7, 12), (8, 12), (12, 9), (13, 9), (12, 10), (13, 10)):
        c[y][x] = "W"
    a["hail"] = rows(c)

    c = blank(); put(c, CLOUD_SMALL, 2, 0)
    lines(c, [(1, 12, 8), (4, 14, 10), (1, 10, 12), (5, 14, 14)])
    a["fog"] = rows(c)

    a["windy"] = windy()

    c = blank(); put(c, CLOUD_SMALL, 2, 0)
    streak(c, 10, 0, 8, up=True)
    lines(c, [(3, 13, 13)], "N")
    a["windy-variant"] = rows(c)

    a["exceptional"] = alert()
    a["unknown"] = unknown()
    return a


def to_image(grid: list[str]) -> Image.Image:
    assert len(grid) == N and all(len(r) == N for r in grid), "grid must be 16x16"
    im = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    for y, row in enumerate(grid):
        for x, ch in enumerate(row):
            if ch != ".":
                im.putpixel((x, y), (*hex_to_rgb(WEATHER_ROLES[LEGEND[ch]]), 255))
    return im


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    icons = art()
    for name, grid in icons.items():
        to_image(grid).save(OUT / f"{name}.png")
    print(f"wrote {len(icons)} icons to {OUT}")
    if "--sheet" in sys.argv:
        path = sys.argv[sys.argv.index("--sheet") + 1]
        s, cols = 12, 4
        names = sorted(icons)
        cell = N * s + 10
        sheet = Image.new("RGB", (cols * cell, ((len(names) + cols - 1) // cols) * (cell + 14)), (20, 20, 40))
        d = ImageDraw.Draw(sheet)
        for i, name in enumerate(names):
            x, y = (i % cols) * cell + 5, (i // cols) * (cell + 14) + 2
            big = to_image(icons[name]).resize((N * s, N * s), Image.NEAREST)
            bg = Image.new("RGBA", big.size, (0, 0, 0, 255))
            bg.alpha_composite(big)
            sheet.paste(bg.convert("RGB"), (x, y + 12))
            d.text((x, y), name, fill=(200, 200, 200))
        sheet.save(path)


if __name__ == "__main__":
    main()
