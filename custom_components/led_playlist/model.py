"""Playlist data model + sanitising (hass-free).

playlist = {"version": 1, "frames": [frame, ...], "groups": [group, ...]}
group    = {first: frame id, last: frame id, times: 2..255}   # frames first..last (consecutive) play `times`
           times in a row, like a repeat sign on a music sheet. No overlap, no nesting. Optional.
frame    = {id, name, duration_ms, background: "#rrggbb", layers: [layer, ...]}   # layers bottom -> top
layer    = {id, type: "pixels"|"text"|"icon"|"image", name, visible, motion (optional, see motion.py), ...}
  frame:  max_fps (optional, 1..25): most pictures a second while something in the frame moves
  image:  still (optional): show an animated file's first frame instead of playing it
  pixels: png  -> "data:image/png;base64,..." (RGBA, same size as the display, alpha 0/255)
  image:  path (HA template, relative to the images folder), fallback (path used when the file is missing /
          the template fails), x, y, scale (integer), recolor {"#src": "#target"}, tolerance (0..255)
  text:   text (HA template, evaluated at publish), fallback (shown on template error / unavailable / unknown), font (registry id, "" = built-in), size (px), color, x, y, w, h (0 = auto),
          align left|center|right, valign top|middle|bottom, antialias, wrap, line_spacing
"""

from __future__ import annotations

import base64
import io
import re
import uuid
from typing import Any

from PIL import Image

from .encoding import MAX_FRAMES, MAX_REPEAT, MIN_DURATION_MS, MIN_REPEAT, make_flags
from .motion import MAX_FPS, normalize_motion

DEFAULT_FALLBACK = "--"
MAX_UI_FRAMES = min(MAX_FRAMES, 256)
MAX_LAYERS = 24
MAX_TEXT = 4000
MAX_DURATION_MS = 3_600_000
PNG_PREFIX = "data:image/png;base64,"
MAX_PNG_B64 = 400_000
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _int(v: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(round(float(v)))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _float(v: Any, default: float, lo: float, hi: float) -> float:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return default
    if n != n:  # NaN
        return default
    n = round(max(lo, min(hi, n)), 2)
    return int(n) if n == int(n) else n


def _color(v: Any, default: str) -> str:
    return v.lower() if isinstance(v, str) and _COLOR_RE.match(v) else default


def _str(v: Any, default: str, limit: int) -> str:
    return v[:limit] if isinstance(v, str) else default


def _id(v: Any) -> str:
    return v if isinstance(v, str) and _ID_RE.match(v) else new_id()


def _choice(v: Any, choices: tuple[str, ...], default: str) -> str:
    return v if v in choices else default


def _clean_png(v: Any, width: int, height: int) -> str:
    if not isinstance(v, str) or not v.startswith(PNG_PREFIX) or len(v) > MAX_PNG_B64:
        return ""
    try:
        data = base64.b64decode(v[len(PNG_PREFIX) :], validate=True)
        with Image.open(io.BytesIO(data)) as im:
            if im.width > 1024 or im.height > 1024:
                return ""
            im.load()
    except Exception:  # noqa: BLE001 - any decoding problem means "drop the layer content"
        return ""
    return v


def blank_png(width: int, height: int) -> str:
    buf = io.BytesIO()
    Image.new("RGBA", (width, height), (0, 0, 0, 0)).save(buf, "PNG", optimize=True)
    return PNG_PREFIX + base64.b64encode(buf.getvalue()).decode()


def new_pixel_layer(width: int, height: int, name: str = "Pixels") -> dict:
    return {
        "id": new_id(),
        "type": "pixels",
        "name": name,
        "visible": True,
        "png": blank_png(width, height),
    }


def new_text_layer(width: int, text: str = "Hello") -> dict:
    return {
        "id": new_id(),
        "type": "text",
        "name": "Text",
        "visible": True,
        "text": text,
        "font": "",
        "size": 12,
        "color": "#ffffff",
        "x": 0,
        "y": 0,
        "w": width,
        "h": 0,
        "align": "left",
        "valign": "top",
        "antialias": False,
        "wrap": True,
        "line_spacing": 0,
        "fallback": DEFAULT_FALLBACK,
    }


def new_image_layer(path: str = "") -> dict:
    return {
        "id": new_id(),
        "type": "image",
        "name": "Image",
        "visible": True,
        "path": path,
        "fallback": "",
        "x": 0,
        "y": 0,
        "fit": "scale",
        "scale": 1,
        "w": 32,
        "h": 32,
        "resize": "crisp",
        "tolerance": 40,
        "recolor": {},
    }


def new_icon_layer(icon: str = "mdi:weather-sunny") -> dict:
    return {
        "id": new_id(),
        "type": "icon",
        "name": "Icon",
        "visible": True,
        "icon": icon,
        "fallback": "mdi:help-circle-outline",
        "size": 16,
        "color": "#ffffff",
        "x": 0,
        "y": 0,
        "antialias": True,
    }


def new_frame(width: int, height: int, name: str = "Frame") -> dict:
    return {
        "id": new_id(),
        "name": name,
        "duration_ms": 3000,
        "background": "#000000",
        "layers": [new_pixel_layer(width, height)],
    }


def default_playlist(width: int, height: int) -> dict:
    frame = new_frame(width, height, "Frame 1")
    frame["layers"].append(new_text_layer(width, "Hello"))
    return {"version": 1, "frames": [frame], "groups": []}


def _position(raw: dict) -> dict:
    return {"x": _int(raw.get("x"), 0, -2048, 2048), "y": _int(raw.get("y"), 0, -2048, 2048)}


def _pixel_fields(raw: dict, width: int, height: int) -> dict:
    return {"png": _clean_png(raw.get("png"), width, height) or blank_png(width, height)}


def _text_fields(raw: dict, width: int, _height: int) -> dict:
    return {
        "text": _str(raw.get("text"), "", MAX_TEXT),
        "font": _str(raw.get("font"), "", 200),
        "size": _int(raw.get("size"), 12, 3, 256),
        "color": _color(raw.get("color"), "#ffffff"),
        **_position(raw),
        "w": _int(raw.get("w"), width, 1, 4096),
        "h": _int(raw.get("h"), 0, 0, 4096),
        "align": _choice(raw.get("align"), ("left", "center", "right"), "left"),
        "valign": _choice(raw.get("valign"), ("top", "middle", "bottom"), "top"),
        "antialias": bool(raw.get("antialias", False)),
        "wrap": bool(raw.get("wrap", True)),
        "line_spacing": _int(raw.get("line_spacing"), 0, -20, 100),
        "fallback": _str(raw.get("fallback"), DEFAULT_FALLBACK, 200),
    }


def _icon_fields(raw: dict, _width: int, _height: int) -> dict:
    return {
        "icon": _str(raw.get("icon"), "", 300),
        "fallback": _str(raw.get("fallback"), "mdi:help-circle-outline", 300),
        "size": _int(raw.get("size"), 16, 6, 256),
        "color": _color(raw.get("color"), "#ffffff"),
        **_position(raw),
        "antialias": bool(raw.get("antialias", True)),
    }


def _recolor_map(raw: Any) -> dict[str, str]:
    """The valid "source colour -> other colour" pairs, at most 32."""
    out: dict[str, str] = {}
    for k, v in (raw.items() if isinstance(raw, dict) else []):
        if len(out) >= 32:
            break
        if all(isinstance(c, str) and _COLOR_RE.match(c) for c in (k, v)) and k.lower() != v.lower():
            out[k.lower()] = v.lower()
    return out


def _image_fields(raw: dict, _width: int, _height: int) -> dict:
    return {
        "path": _str(raw.get("path"), "", 300),
        "fallback": _str(raw.get("fallback"), "", 300),
        **_position(raw),
        "fit": _choice(raw.get("fit"), ("scale", "width", "height", "exact"), "scale"),
        "scale": _float(raw.get("scale"), 1.0, 0.05, 16.0),
        "w": _int(raw.get("w"), 32, 1, 1024),
        "h": _int(raw.get("h"), 32, 1, 1024),
        "resize": _choice(raw.get("resize"), ("crisp", "smooth"), "crisp"),
        "tolerance": _int(raw.get("tolerance"), 40, 0, 255),
        "recolor": _recolor_map(raw.get("recolor")),
    }


_LAYER_FIELDS = {"pixels": _pixel_fields, "text": _text_fields, "icon": _icon_fields, "image": _image_fields}


def normalize_layer(raw: Any, width: int, height: int) -> dict | None:
    """A layer with every field present and in range, or None if it is not a layer of a known type."""
    if not isinstance(raw, dict):
        return None
    kind = raw.get("type")
    if not isinstance(kind, str) or kind not in _LAYER_FIELDS:
        return None
    layer = {
        "id": _id(raw.get("id")),
        "type": kind,
        "name": _str(raw.get("name"), "Layer", 60),
        "visible": bool(raw.get("visible", True)),
        **_LAYER_FIELDS[kind](raw, width, height),
    }
    # optional keys, only present when they change something
    if motion := normalize_motion(raw.get("motion"), width, height):
        layer["motion"] = motion
    if kind == "image" and raw.get("still"):
        layer["still"] = True
    return layer


def normalize_frame(raw: Any, width: int, height: int) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    layers = []
    seen: set[str] = set()
    for item in (raw.get("layers") or [])[:MAX_LAYERS]:
        layer = normalize_layer(item, width, height)
        if layer is None:
            continue
        while layer["id"] in seen:
            layer["id"] = new_id()
        seen.add(layer["id"])
        layers.append(layer)
    max_fps = _int(raw.get("max_fps"), MAX_FPS, 1, MAX_FPS)
    return {
        **({"max_fps": max_fps} if max_fps < MAX_FPS else {}),
        "id": _id(raw.get("id")),
        "name": _str(raw.get("name"), "Frame", 60),
        "duration_ms": _int(raw.get("duration_ms"), 3000, MIN_DURATION_MS, MAX_DURATION_MS),
        "background": _color(raw.get("background"), "#000000"),
        "layers": layers,
    }


def normalize_playlist(raw: Any, width: int, height: int) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    frames = []
    seen: set[str] = set()
    for item in (raw.get("frames") or [])[:MAX_UI_FRAMES]:
        frame = normalize_frame(item, width, height)
        while frame["id"] in seen:
            frame["id"] = new_id()
        seen.add(frame["id"])
        frames.append(frame)
    if not frames:
        return default_playlist(width, height)
    return {"version": 1, "frames": frames, "groups": normalize_groups(raw.get("groups"), frames)}


def normalize_groups(raw: Any, frames: list[dict]) -> list[dict]:
    """Keep the groups that are valid for these frames, in playlist order.

    A group needs two known frames in order, and 2..255 repeats. A group that overlaps one that
    starts earlier is dropped (no nesting). Frames are referenced by id so moving frames around
    in the editor does not silently shift a group onto other frames.
    """
    position = {f["id"]: i for i, f in enumerate(frames)}
    found: list[tuple[int, int, int]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        first, last = position.get(item.get("first")), position.get(item.get("last"))
        if first is None or last is None or first > last:
            continue
        times = _int(item.get("times"), 0, 0, MAX_REPEAT)
        if times < MIN_REPEAT:
            continue
        found.append((first, last, times))
    groups: list[dict] = []
    end = -1
    for first, last, times in sorted(found):
        if first <= end:
            continue
        groups.append({"first": frames[first]["id"], "last": frames[last]["id"], "times": times})
        end = last
    return groups


def frame_flags(playlist: dict) -> list[int]:
    """The wire flags word of every frame (see encoding.py), from a normalised playlist."""
    frames = playlist["frames"]
    flags = [0] * len(frames)
    position = {f["id"]: i for i, f in enumerate(frames)}
    for g in playlist.get("groups") or []:
        first, last = position[g["first"]], position[g["last"]]
        flags[first] |= make_flags(True, False)
        flags[last] |= make_flags(False, True, g["times"])
    return flags


def has_template(text: str) -> bool:
    return "{{" in text or "{%" in text or "{#" in text


_BAD_VALUE = re.compile(r"\b(unavailable|unknown)\b", re.IGNORECASE)


def is_bad_value(text: str) -> bool:
    """A template result that must not be frozen onto the display (entity unavailable/unknown)."""
    return bool(_BAD_VALUE.search(text))


# ------------------------------------------------------------ playlist library
MAX_PLAYLISTS = 50
DEFAULT_PLAYLIST_NAME = "Default"


def clean_playlist_name(raw: Any, fallback: str = "Playlist") -> str:
    name = " ".join(str(raw or "").split())[:60]
    return name or fallback


def unique_name(name: str, taken: list[str]) -> str:
    """``name`` made unique among ``taken`` (case-insensitive): "Night", "Night 2", "Night 3"..."""
    lowered = {t.casefold() for t in taken}
    if name.casefold() not in lowered:
        return name
    n = 2
    while f"{name[:55]} {n}".casefold() in lowered:
        n += 1
    return f"{name[:55]} {n}"


def normalize_library(raw: Any, width: int, height: int) -> dict:
    """The stored set of named playlists of one display.

    Accepts the older single-playlist format (``{"frames": [...]}``) and turns it into one playlist
    called "Default"; always returns at least one playlist, with unique ids and unique names.
    """
    raw = raw if isinstance(raw, dict) else {}
    items = raw.get("playlists") if isinstance(raw.get("playlists"), list) else None
    if items is None:
        items = [{"name": DEFAULT_PLAYLIST_NAME, "playlist": raw}] if raw.get("frames") else []
    playlists: list[dict] = []
    ids: set[str] = set()
    for item in items[:MAX_PLAYLISTS]:
        if not isinstance(item, dict):
            continue
        pid = _id(item.get("id"))
        while pid in ids:
            pid = new_id()
        ids.add(pid)
        name = unique_name(
            clean_playlist_name(item.get("name"), f"Playlist {len(playlists) + 1}"), [p["name"] for p in playlists]
        )
        playlists.append({"id": pid, "name": name, "playlist": normalize_playlist(item.get("playlist"), width, height)})
    if not playlists:
        playlists.append(
            {"id": new_id(), "name": DEFAULT_PLAYLIST_NAME, "playlist": default_playlist(width, height)}
        )
    return {"version": 2, "playlists": playlists}


def find_playlist(library: dict, ref: Any) -> dict | None:
    """A playlist entry by id, else by name (case-insensitive)."""
    if not isinstance(ref, str) or not ref.strip():
        return None
    ref = ref.strip()
    for p in library["playlists"]:
        if p["id"] == ref:
            return p
    for p in library["playlists"]:
        if p["name"].casefold() == ref.casefold():
            return p
    return None
