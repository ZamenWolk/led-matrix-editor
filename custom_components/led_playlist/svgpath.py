"""Rasterize a single SVG path (the Material Design Icons format) without any native dependency.

svg.path reads the path; here its segments are flattened to polygons and filled. Fill rule is nonzero, like SVG's
default, so the holes MDI draws with opposite winding work. Coverage is exact horizontally and sampled vertically.
"""

from __future__ import annotations

import re
from functools import lru_cache

from PIL import Image
from svg.path import parse_path as read_path
from svg.path.path import Arc, Close, CubicBezier, Line, Move, QuadraticBezier

# svg.path silently drops what follows an unknown letter: refuse it up front
_PATH_TEXT = re.compile(r"[MmZzLlHhVvCcSsQqTtAaEe0-9+\-.,\s]*")
MAX_LENGTH = 100_000  # characters; the longest Material icon is a few thousand
MAX_POINTS = 200_000


class PathError(ValueError):
    pass


def _steps(segment) -> int:
    """How many straight pieces stand in for a segment."""
    if isinstance(segment, (CubicBezier, QuadraticBezier)):
        return 16
    if isinstance(segment, Arc) and segment.start != segment.end and segment.radius.real and segment.radius.imag:
        return max(2, int(abs(segment.delta) / 5) + 1)  # one every 5 degrees
    return 1


def _segments(d: str):
    if len(d) > MAX_LENGTH:
        raise PathError("path too long")
    if not _PATH_TEXT.fullmatch(d):
        raise PathError("unknown command")
    try:
        return read_path(d)
    except (ValueError, AssertionError, IndexError) as err:  # the ways svg.path reports a broken path
        raise PathError(f"broken path: {err}") from err


def parse_path(d: str) -> list[list[tuple[float, float]]]:
    """Flatten a path into closed polygons (one per sub-path)."""
    subpaths: list[list[complex]] = [[]]
    total = 0
    for segment in _segments(d):
        if isinstance(segment, Close):
            subpaths.append([])
            continue
        if isinstance(segment, Move):
            subpaths.append([segment.end])
            continue
        assert isinstance(segment, (Line, Arc, CubicBezier, QuadraticBezier))
        steps = _steps(segment)
        total += steps
        if total > MAX_POINTS:
            raise PathError("path too complex")
        points = subpaths[-1]
        if not points:  # drawing straight after a Z starts where that sub-path started
            points.append(segment.start)
        points.extend(segment.point(k / steps) for k in range(1, steps))
        points.append(segment.end)  # exactly, not through the arithmetic
    return [[(p.real, p.imag) for p in points] for points in subpaths if len(points) >= 3]


def _edges(polygons, k: float) -> list[tuple[float, float, float, float, int]]:
    """The non-horizontal sides, scaled by ``k``, as (ymin, ymax, x_at_ymin, dx/dy, direction)."""
    edges = []
    for poly in polygons:
        pts = [(px * k, py * k) for px, py in poly]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1], strict=True):
            if y0 < y1:
                edges.append((y0, y1, x0, (x1 - x0) / (y1 - y0), 1))
            elif y1 < y0:
                edges.append((y1, y0, x1, (x0 - x1) / (y0 - y1), -1))
    edges.sort()
    return edges


def _add_span(line: list[float], xa: float, xb: float, weight: float) -> None:
    """Add ``weight`` times the covered part of every pixel between ``xa`` and ``xb``."""
    ia, ib = int(xa), int(xb)
    if ia == ib:
        line[ia] += (xb - xa) * weight
        return
    line[ia] += (ia + 1 - xa) * weight
    for px in range(ia + 1, ib):
        line[px] += weight
    if ib < len(line):
        line[ib] += (xb - ib) * weight


def _fill_row(line: list[float], hits: list[tuple[float, int]], weight: float) -> None:
    """One sample row: fill between the crossings while the winding number is not zero."""
    wind = 0
    for (xa, d), (xb, _d2) in zip(hits, hits[1:], strict=False):
        wind += d
        if wind == 0:
            continue
        xa, xb = max(0.0, xa), min(float(len(line)), xb)
        if xb > xa:
            _add_span(line, xa, xb, weight)


def coverage(polygons, size: int, view: float = 24.0, sub: int = 8) -> list[list[float]]:
    """Per-pixel coverage 0..1 of the polygons scaled from a ``view`` x ``view`` box to ``size`` px (nonzero rule)."""
    edges = _edges(polygons, size / view)
    cov = [[0.0] * size for _ in range(size)]
    for row in range(size * sub if edges else 0):
        y = (row + 0.5) / sub
        hits = sorted((e[2] + (y - e[0]) * e[3], e[4]) for e in edges if e[0] <= y < e[1])
        _fill_row(cov[row // sub], hits, 1.0 / sub)
    return cov


@lru_cache(maxsize=256)
def rasterize(path: str, size: int) -> Image.Image:
    """An 'L' mask (0..255) of the path in a size x size box. Raises PathError for a broken path."""
    polys = parse_path(path)
    cov = coverage(polys, size)
    data = bytes(min(255, round(v * 255)) for line in cov for v in line)
    return Image.frombytes("L", (size, size), data)
