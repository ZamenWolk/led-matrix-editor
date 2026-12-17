"""Rasterize a single SVG path (the Material Design Icons format) without any native dependency.

Supports M L H V C S Q T A Z (absolute and relative). Fill rule is nonzero, like SVG's default, so the
holes MDI draws with opposite winding work. Coverage is exact horizontally and sampled vertically.
"""

from __future__ import annotations

import math
import re
from functools import lru_cache

from PIL import Image

_NUMBER = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")
_ARGS = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
MAX_POINTS = 200_000


class PathError(ValueError):
    pass


class _Scanner:
    def __init__(self, d: str) -> None:
        self.d, self.i = d, 0

    def skip(self) -> None:
        while self.i < len(self.d) and self.d[self.i] in " ,\t\r\n":
            self.i += 1

    def command(self) -> str | None:
        self.skip()
        if self.i < len(self.d) and self.d[self.i].isalpha():
            c = self.d[self.i]
            self.i += 1
            return c
        return None

    def more_numbers(self) -> bool:
        self.skip()
        return self.i < len(self.d) and (self.d[self.i] in "+-." or self.d[self.i].isdigit())

    def number(self) -> float:
        self.skip()
        m = _NUMBER.match(self.d, self.i)
        if not m:
            raise PathError(f"number expected at {self.i}")
        self.i = m.end()
        return float(m.group())

    def flag(self) -> int:
        """Arc flags are a single 0/1 character and may be written without separators ("011")."""
        self.skip()
        if self.i >= len(self.d) or self.d[self.i] not in "01":
            raise PathError(f"arc flag expected at {self.i}")
        self.i += 1
        return int(self.d[self.i - 1])


def _arc_points(x1, y1, rx, ry, phi_deg, fa, fs, x2, y2):
    """Points along an SVG elliptical arc (endpoint form, SVG spec F.6.5), excluding the start."""
    if (x1, y1) == (x2, y2):
        return []
    rx, ry = abs(rx), abs(ry)
    if rx == 0 or ry == 0:
        return [(x2, y2)]
    phi = math.radians(phi_deg % 360)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    x1p, y1p = cp * dx + sp * dy, -sp * dx + cp * dy
    lam = x1p**2 / rx**2 + y1p**2 / ry**2
    if lam > 1:
        s = math.sqrt(lam)
        rx, ry = rx * s, ry * s
    num = rx**2 * ry**2 - rx**2 * y1p**2 - ry**2 * x1p**2
    den = rx**2 * y1p**2 + ry**2 * x1p**2
    coef = math.sqrt(max(0.0, num / den)) if den else 0.0
    if fa == fs:
        coef = -coef
    cxp, cyp = coef * rx * y1p / ry, -coef * ry * x1p / rx
    cx, cy = cp * cxp - sp * cyp + (x1 + x2) / 2, sp * cxp + cp * cyp + (y1 + y2) / 2

    def ang(ux, uy, vx, vy):
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a

    t1 = ang(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dt = ang((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not fs and dt > 0:
        dt -= 2 * math.pi
    elif fs and dt < 0:
        dt += 2 * math.pi
    steps = max(2, int(abs(dt) / math.radians(5)) + 1)
    pts = []
    for k in range(1, steps + 1):
        t = t1 + dt * k / steps
        x = cp * rx * math.cos(t) - sp * ry * math.sin(t) + cx
        y = sp * rx * math.cos(t) + cp * ry * math.sin(t) + cy
        pts.append((x, y))
    pts[-1] = (x2, y2)
    return pts


def _bezier(p0, p1, p2, p3, steps=16):
    out = []
    for k in range(1, steps + 1):
        t = k / steps
        u = 1 - t
        out.append((
            u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
            u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1],
        ))
    return out


def parse_path(d: str) -> list[list[tuple[float, float]]]:
    """Flatten a path into closed polygons (one per sub-path)."""
    sc = _Scanner(d)
    subpaths: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    x = y = sx = sy = 0.0
    last_c2 = last_q = None  # reflected control points for S / T
    cmd = None
    total = 0
    while True:
        c = sc.command()
        if c is not None:
            if c.upper() not in _ARGS:
                raise PathError(f"unknown command {c!r}")
            cmd = c
            if cmd in "Zz":
                if cur:
                    subpaths.append(cur)
                    cur = []
                x, y = sx, sy
                last_c2 = last_q = None
                continue
        elif cmd is None or cmd in "Zz" or not sc.more_numbers():
            break
        rel = cmd.islower()
        k = cmd.upper()
        ox, oy = (x, y) if rel else (0.0, 0.0)
        if k == "M":
            nx, ny = sc.number() + ox, sc.number() + oy
            if cur:
                subpaths.append(cur)
            cur = [(nx, ny)]
            x, y, sx, sy = nx, ny, nx, ny
            cmd = "l" if rel else "L"  # further pairs are implicit line-tos
            last_c2 = last_q = None
            continue
        if not cur:
            cur = [(x, y)]
        if k == "L":
            x, y = sc.number() + ox, sc.number() + oy
            cur.append((x, y))
            last_c2 = last_q = None
        elif k == "H":
            x = sc.number() + (x if rel else 0.0)
            cur.append((x, y))
            last_c2 = last_q = None
        elif k == "V":
            y = sc.number() + (y if rel else 0.0)
            cur.append((x, y))
            last_c2 = last_q = None
        elif k in "CS":
            if k == "C":
                c1 = (sc.number() + ox, sc.number() + oy)
            else:
                c1 = (2 * x - last_c2[0], 2 * y - last_c2[1]) if last_c2 else (x, y)
            c2 = (sc.number() + ox, sc.number() + oy)
            end = (sc.number() + ox, sc.number() + oy)
            cur.extend(_bezier((x, y), c1, c2, end))
            x, y = end
            last_c2, last_q = c2, None
        elif k in "QT":
            if k == "Q":
                q = (sc.number() + ox, sc.number() + oy)
            else:
                q = (2 * x - last_q[0], 2 * y - last_q[1]) if last_q else (x, y)
            end = (sc.number() + ox, sc.number() + oy)
            c1 = (x + 2 / 3 * (q[0] - x), y + 2 / 3 * (q[1] - y))
            c2 = (end[0] + 2 / 3 * (q[0] - end[0]), end[1] + 2 / 3 * (q[1] - end[1]))
            cur.extend(_bezier((x, y), c1, c2, end))
            x, y = end
            last_q, last_c2 = q, None
        elif k == "A":
            rx, ry, rot = sc.number(), sc.number(), sc.number()
            fa, fs = sc.flag(), sc.flag()
            nx, ny = sc.number() + ox, sc.number() + oy
            cur.extend(_arc_points(x, y, rx, ry, rot, fa, fs, nx, ny))
            x, y = nx, ny
            last_c2 = last_q = None
        total += len(cur)
        if total > MAX_POINTS:
            raise PathError("path too complex")
    if cur:
        subpaths.append(cur)
    return [p for p in subpaths if len(p) >= 3]


def coverage(polygons, size: int, view: float = 24.0, sub: int = 8) -> list[list[float]]:
    """Per-pixel coverage 0..1 of the polygons scaled from a ``view`` x ``view`` box to ``size`` px (nonzero rule)."""
    k = size / view
    edges = []  # (ymin, ymax, x_at_ymin, dx/dy, direction)
    for poly in polygons:
        pts = [(px * k, py * k) for px, py in poly]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1], strict=True):
            if y0 == y1:
                continue
            if y0 < y1:
                edges.append((y0, y1, x0, (x1 - x0) / (y1 - y0), 1))
            else:
                edges.append((y1, y0, x1, (x0 - x1) / (y0 - y1), -1))
    cov = [[0.0] * size for _ in range(size)]
    if not edges:
        return cov
    edges.sort()
    weight = 1.0 / sub
    for row in range(size * sub):
        y = (row + 0.5) / sub
        hits = [(e[2] + (y - e[0]) * e[3], e[4]) for e in edges if e[0] <= y < e[1]]
        if not hits:
            continue
        hits.sort()
        line = cov[row // sub]
        wind = 0
        for (xa, d), (xb, _d2) in zip(hits, hits[1:], strict=False):
            wind += d
            if wind == 0:
                continue
            xa, xb = max(0.0, xa), min(float(size), xb)
            if xb <= xa:
                continue
            ia, ib = int(xa), int(xb)
            if ia == ib:
                line[ia] += (xb - xa) * weight
            else:
                line[ia] += (ia + 1 - xa) * weight
                for px in range(ia + 1, ib):
                    line[px] += weight
                if ib < size:
                    line[ib] += (xb - ib) * weight
    return cov


@lru_cache(maxsize=256)
def rasterize(path: str, size: int) -> Image.Image:
    """An 'L' mask (0..255) of the path in a size x size box. Raises PathError for a broken path."""
    polys = parse_path(path)
    cov = coverage(polys, size)
    data = bytes(min(255, round(v * 255)) for line in cov for v in line)
    return Image.frombytes("L", (size, size), data)
