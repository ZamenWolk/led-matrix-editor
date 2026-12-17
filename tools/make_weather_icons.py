"""Generate the bundled 16x16 weather icons (one PNG per Home Assistant weather state).

Every part of an icon is drawn in one flat "role" colour (sun, cloud, rain, ...), with no anti-aliasing,
so the editor can recolour each part independently:  python tools/make_weather_icons.py
"""

import math
import sys
import types
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).parent.parent
pkg = types.ModuleType("lp")
pkg.__path__ = [str(ROOT / "custom_components" / "led_playlist")]
sys.modules["lp"] = pkg
from lp.images import WEATHER_ROLES, hex_to_rgb  # noqa: E402

N = 16
OUT = ROOT / "custom_components" / "led_playlist" / "icons" / "weather"


class Icon:
    def __init__(self) -> None:
        self.px: dict[tuple[int, int], str] = {}

    def put(self, pts, role: str) -> None:
        for x, y in pts:
            if 0 <= x < N and 0 <= y < N:
                self.px[(x, y)] = role

    def erase(self, pts) -> None:
        for p in pts:
            self.px.pop(p, None)

    def image(self) -> Image.Image:
        im = Image.new("RGBA", (N, N), (0, 0, 0, 0))
        for (x, y), role in self.px.items():
            im.putpixel((x, y), hex_to_rgb(WEATHER_ROLES[role]) + (255,))
        return im


def disc(cx: float, cy: float, r: float):
    return {(x, y) for x in range(N) for y in range(N) if (x + 0.5 - cx) ** 2 + (y + 0.5 - cy) ** 2 <= r * r}


def grow(pts, k: int = 1):
    out = set(pts)
    for x, y in pts:
        for dx in range(-k, k + 1):
            for dy in range(-k, k + 1):
                out.add((x + dx, y + dy))
    return out


def cloud(ox: int = 0, oy: int = 0, w: int = 13):
    """A puffy cloud with two bumps, w px wide, top-left at (ox, oy), 8 px tall."""
    pts = disc(ox + 3.6, oy + 5.0, 2.7) | disc(ox + 7.0, oy + 3.2, 3.2) | disc(ox + w - 3.4, oy + 4.8, 3.0)
    pts |= {(x, y) for x in range(ox + 2, ox + w - 1) for y in range(oy + 5, oy + 8)}
    pts |= {(ox + 1, oy + 6), (ox + 1, oy + 7), (ox + w - 1, oy + 6), (ox + w - 1, oy + 7)}
    return {p for p in pts if p[1] <= oy + 7}


def sun(cx: float, cy: float, r: float, ray: int = 2):
    pts = disc(cx, cy, r)
    rays = set()
    for k in range(8):
        a = k * math.pi / 4
        diag = k % 2 == 1
        for d in range(int(r + 1.6), int(r + 1.6) + (ray - (1 if diag else 0))):
            rays.add((int(round(cx - 0.5 + math.cos(a) * d)), int(round(cy - 0.5 + math.sin(a) * d))))
    return pts, rays


def bolt(ox: int, oy: int):
    rows = ["..##", ".##.", "####", "..##", ".##.", ".#.."]
    return {(ox + x, oy + y) for y, row in enumerate(rows) for x, c in enumerate(row) if c == "#"}


def drops(points):
    return {(x, y) for x, y in points} | {(x, y + 1) for x, y in points}


def with_cloud(icon: Icon, c, under=None) -> None:
    icon.erase(grow(c, 1))
    icon.put(c, "cloud")


def make() -> dict[str, Icon]:
    icons: dict[str, Icon] = {}

    i = Icon(); d, r = sun(7.5, 7.5, 3.2, 2); i.put(d, "sun"); i.put(r, "sun"); icons["sunny"] = i

    i = Icon(); m = disc(7.5, 7.5, 5.2) - disc(10.2, 5.6, 4.6); i.put(m, "moon")
    i.put({(12, 10), (3, 3), (13, 3)}, "moon"); icons["clear-night"] = i

    i = Icon(); d, r = sun(5.0, 5.0, 2.6, 2); i.put(d, "sun"); i.put(r, "sun")
    with_cloud(i, cloud(3, 6, 13)); icons["partlycloudy"] = i

    i = Icon(); i.put(cloud(5, 0, 10), "cloud"); i.erase(grow(cloud(0, 5, 13), 1)); i.put(cloud(0, 5, 13), "cloud"); icons["cloudy"] = i

    def raining(name, pts, extra=None, bolt_at=None):
        i = Icon(); i.put(cloud(1, 1, 13), "cloud"); i.put(drops(pts), "rain")
        if bolt_at: i.put(bolt(*bolt_at), "bolt")
        if extra: i.put(extra[0], extra[1])
        icons[name] = i

    raining("rainy", [(4, 11), (8, 12), (12, 11)])
    raining("pouring", [(3, 10), (6, 12), (9, 10), (12, 12), (4, 14)])
    icons["pouring"].put(drops([(9, 14)]) | {(13, 14)}, "rain")
    i = Icon(); i.put(cloud(1, 0, 13), "cloud"); i.put(bolt(6, 8), "bolt"); icons["lightning"] = i
    raining("lightning-rainy", [(3, 11), (13, 11)], bolt_at=(6, 9))
    icons["lightning-rainy"].px = {p: r for p, r in icons["lightning-rainy"].px.items()}
    i = Icon(); i.put(cloud(1, 1, 13), "cloud"); i.put({(4, 11), (3, 12), (5, 12), (4, 13), (8, 12), (7, 13), (9, 13), (8, 14), (12, 11), (11, 12), (13, 12), (12, 13)}, "snow"); icons["snowy"] = i
    i = Icon(); i.put(cloud(1, 1, 13), "cloud"); i.put(drops([(4, 11), (12, 11)]), "rain"); i.put({(8, 11), (7, 12), (9, 12), (8, 13)}, "snow"); icons["snowy-rainy"] = i
    i = Icon(); i.put(cloud(1, 1, 13), "cloud")
    for x, y in [(4, 11), (8, 12), (12, 11)]:
        i.put({(x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)}, "snow")
    icons["hail"] = i
    i = Icon(); i.put(cloud(2, 0, 11), "cloud")
    for y in (9, 11, 13):
        i.put({(x, y) for x in range(2, 14)}, "cloud")
    icons["fog"] = i

    def wind_lines(i, ox, oy):
        i.put({(ox + x, oy) for x in range(0, 9)} | {(ox + 9, oy), (ox + 10, oy - 1), (ox + 10, oy - 2), (ox + 9, oy - 3), (ox + 8, oy - 3)}, "wind")
        i.put({(ox + x, oy + 3) for x in range(2, 11)} | {(ox + 11, oy + 3), (ox + 12, oy + 4), (ox + 12, oy + 5), (ox + 11, oy + 6), (ox + 10, oy + 6)}, "wind")
        i.put({(ox + x, oy + 6) for x in range(0, 7)}, "wind")
    i = Icon(); wind_lines(i, 1, 4); icons["windy"] = i
    i = Icon(); i.put(cloud(0, 0, 11), "cloud"); i.put({(x, 10) for x in range(1, 10)} | {(10, 10), (11, 9), (11, 8), (10, 7), (9, 7)}, "wind")
    i.put({(x, 13) for x in range(4, 13)} | {(13, 13), (14, 12)}, "wind"); icons["windy-variant"] = i

    i = Icon(); i.put({(x, y) for x in (7, 8) for y in range(2, 10)} | {(7, 12), (8, 12), (7, 13), (8, 13)}, "alert"); icons["exceptional"] = i
    q = [(5, 3), (6, 2), (7, 2), (8, 2), (9, 2), (10, 3), (10, 4), (10, 5), (9, 6), (8, 7), (7, 8), (7, 9), (7, 12), (7, 13)]
    i = Icon(); i.put({(x + 0, y) for x, y in q}, "cloud"); i.put({(x + 1, y) for x, y in q if x in (7, 10) or y in (2, 3, 12, 13)}, "cloud"); icons["unknown"] = i
    return icons


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    icons = make()
    for name, icon in icons.items():
        icon.image().save(OUT / f"{name}.png")
    # contact sheet for eyeballing (not committed)
    scale, pad = 10, 4
    cols = 4
    rows = (len(icons) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (N * scale + pad) + pad, rows * (N * scale + pad) + pad), (20, 20, 20))
    for k, (name, icon) in enumerate(icons.items()):
        big = icon.image().resize((N * scale, N * scale), Image.Resampling.NEAREST)
        sheet.paste(big, (pad + (k % cols) * (N * scale + pad), pad + (k // cols) * (N * scale + pad)), big)
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if out:
        sheet.save(out)
    print(f"wrote {len(icons)} icons to {OUT}")


if __name__ == "__main__":
    main()
