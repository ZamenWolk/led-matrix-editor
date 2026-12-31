"""Layers that change while a frame is shown: where a moving layer is, and when the picture changes (hass-free).

layer["motion"] = {"mode": "scroll"|"slide"|"bounce", "speed": pixels per second, ...}
  scroll  direction left|right|up|down: enters on one side, leaves on the other, and starts again
  slide   to_x, to_y: from the layer's X/Y to there, then stays
  bounce  box [x, y, w, h], direction (also up-left, down-right...): stays inside the box

A clock (Path for motion, Playback for an animated image) answers two questions about a time in ms since the
frame appeared: what does it show (`state`), and when does that next change (`next_change`).
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable
from fractions import Fraction
from itertools import accumulate
from math import ceil, gcd, lcm
from typing import Any

from .encoding import MIN_DURATION_MS

MODES = ("scroll", "slide", "bounce")
SCROLL_DIRECTIONS = ("left", "right", "up", "down")
BOUNCE_DIRECTIONS = (*SCROLL_DIRECTIONS, "up-left", "up-right", "down-left", "down-right")
MIN_SPEED, MAX_SPEED, DEFAULT_SPEED = 1.0, 500.0, 20.0
MAX_FPS = 1000 // MIN_DURATION_MS  # the display shows a picture for MIN_DURATION_MS at least


def _number(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    return default if n != n else max(lo, min(hi, n))  # n != n: NaN


def _whole(value: Any, default: int, lo: int = -2048, hi: int = 2048) -> int:
    return round(_number(value, default, lo, hi))


def _scroll_fields(raw: dict, _width: int, _height: int) -> dict:
    direction = raw.get("direction")
    return {"direction": direction if direction in SCROLL_DIRECTIONS else "left"}


def _slide_fields(raw: dict, _width: int, _height: int) -> dict:
    return {"to_x": _whole(raw.get("to_x"), 0), "to_y": _whole(raw.get("to_y"), 0)}


def _bounce_fields(raw: dict, width: int, height: int) -> dict:
    box = raw.get("box")
    box = box if isinstance(box, list) and len(box) == 4 else [0, 0, width, height]
    direction = raw.get("direction")
    return {
        "direction": direction if direction in BOUNCE_DIRECTIONS else "down-right",
        "box": [_whole(box[0], 0), _whole(box[1], 0), _whole(box[2], width, 1), _whole(box[3], height, 1)],
    }


_MODE_FIELDS = {"scroll": _scroll_fields, "slide": _slide_fields, "bounce": _bounce_fields}


def normalize_motion(raw: Any, width: int, height: int) -> dict | None:
    """The motion of a layer with every field in range, or None for a layer that stays put."""
    if not isinstance(raw, dict) or raw.get("mode") not in MODES:
        return None
    speed = round(_number(raw.get("speed"), DEFAULT_SPEED, MIN_SPEED, MAX_SPEED), 2)
    return {
        "mode": raw["mode"],
        "speed": int(speed) if speed == int(speed) else speed,
        **_MODE_FIELDS[raw["mode"]](raw, width, height),
    }


def step_of(speed: float, max_fps: int) -> tuple[int, Fraction]:
    """(pixels per step, ms per step): the fewest pixels at a time that stay within ``max_fps`` pictures a second."""
    exact = Fraction(round(speed * 100), 100)
    pixels = max(1, ceil(exact / max_fps))
    return pixels, 1000 * pixels / exact


class Path:
    """A moving layer. ``at(step)`` is where its top-left corner is; ``steps`` is one loop (or the whole way)."""

    def __init__(self, step_ms: Fraction, steps: int, loops: bool, at: Callable[[int], tuple[int, int]]) -> None:
        self.step_ms, self.steps, self.loops, self.at = step_ms, steps, loops, at
        self.length_ms = step_ms * steps

    def _step(self, t: int) -> int:
        return int((t + Fraction(1, 2)) // self.step_ms)  # times are whole ms: round to the nearest step

    def state(self, t: int) -> tuple[int, int]:
        step = self._step(t)
        return self.at(step % self.steps if self.loops else min(step, self.steps))

    def next_change(self, t: int) -> int | None:
        step = self._step(t) + 1
        if (self.loops and self.steps < 2) or (not self.loops and step > self.steps):
            return None
        return round(step * self.step_ms)


class Playback:
    """The frames of an animated image, over and over."""

    loops = True

    def __init__(self, durations: list[int]) -> None:
        self.ends = list(accumulate(durations))
        self.length_ms = Fraction(self.ends[-1])

    def state(self, t: int) -> int:
        return bisect_right(self.ends, t % self.ends[-1])

    def next_change(self, t: int) -> int | None:
        return t - t % self.ends[-1] + self.ends[self.state(t)]


def _scroll(motion: dict, home: tuple[int, int], sprite: tuple[int, int], size: tuple[int, int],
            pixels: int, step_ms: Fraction) -> Path:
    (x, y), (w, h), (width, height) = home, sprite, size
    direction = motion["direction"]
    distance = width + w if direction in ("left", "right") else height + h
    at = {
        "left": lambda k: (width - k * pixels, y),
        "right": lambda k: (k * pixels - w, y),
        "up": lambda k: (x, height - k * pixels),
        "down": lambda k: (x, k * pixels - h),
    }[direction]
    return Path(step_ms, ceil(distance / pixels), True, at)


def _slide(delta: tuple[int, int], home: tuple[int, int], pixels: int, step_ms: Fraction) -> Path:
    (dx, dy), (x, y) = delta, home
    distance = max(abs(dx), abs(dy))

    def at(k: int) -> tuple[int, int]:
        done = min(k * pixels, distance) / distance if distance else 0
        return x + round(dx * done), y + round(dy * done)

    return Path(step_ms, ceil(distance / pixels), False, at)


def _bounce_axis(start: int, edge: int, room: int, heading: int, pixels: int) -> tuple[Callable[[int], int], int]:
    """One axis between ``edge`` and ``edge + room``: (position after k steps, steps in one loop).

    ``room`` is negative when the layer is larger than the box: it then moves so that all of it gets seen.
    """
    lo, hi = sorted((edge, edge + room))
    span = hi - lo
    start = max(lo, min(hi, start))
    if not heading or not span:
        return lambda _k: start, 1
    offset = start - lo if heading > 0 else 2 * span - (start - lo)

    def at(k: int) -> int:
        v = (offset + k * pixels) % (2 * span)
        return lo + min(v, 2 * span - v)

    return at, 2 * span // gcd(2 * span, pixels)


def _bounce(motion: dict, home: tuple[int, int], sprite: tuple[int, int], pixels: int, step_ms: Fraction) -> Path:
    left, top, box_w, box_h = motion["box"]
    direction = motion["direction"]
    across = 1 if "right" in direction else -1 if "left" in direction else 0
    down = 1 if "down" in direction else -1 if "up" in direction else 0
    x, x_loop = _bounce_axis(home[0], left, box_w - sprite[0], across, pixels)
    y, y_loop = _bounce_axis(home[1], top, box_h - sprite[1], down, pixels)
    return Path(step_ms, lcm(x_loop, y_loop), True, lambda k: (x(k), y(k)))


def path_for(layer: dict, home: tuple[int, int], sprite: tuple[int, int], size: tuple[int, int],
             max_fps: int) -> Path:
    """The path of a moving ``layer``. ``home`` / ``sprite``: corner and size of what it draws when it stays put."""
    motion = layer["motion"]
    pixels, step_ms = step_of(motion["speed"], max_fps)
    if motion["mode"] == "scroll":
        return _scroll(motion, home, sprite, size, pixels, step_ms)
    if motion["mode"] == "slide":  # to_x / to_y are where the layer's X / Y end up
        delta = motion["to_x"] - layer.get("x", 0), motion["to_y"] - layer.get("y", 0)
        return _slide(delta, home, pixels, step_ms)
    return _bounce(motion, home, sprite, pixels, step_ms)


def change_times(clocks: list, duration_ms: int, gap_ms: int, limit: int) -> list[int]:
    """When a new picture is needed, from 0 until ``duration_ms``, never closer than ``gap_ms``."""
    times = [0]
    while True:
        changes = [t for clock in clocks if (t := clock.next_change(times[-1])) is not None]
        if not changes:
            return times
        t = max(min(changes), times[-1] + gap_ms)
        if t > duration_ms - MIN_DURATION_MS:  # the last picture must be long enough to be shown
            return times
        if len(times) >= limit:
            raise ValueError(f"more than {limit} pictures: shorten the time or lower the images per second")
        times.append(t)


def common_loop_ms(clocks: list) -> int | None:
    """After how long all clocks start over together, or None if one of them comes to an end."""
    moving = [c for c in clocks if c.next_change(0) is not None]
    if not moving or not all(c.loops for c in moving):
        return None
    top = lcm(*(c.length_ms.numerator for c in moving))
    bottom = gcd(*(c.length_ms.denominator for c in moving))
    return round(Fraction(top, bottom))
