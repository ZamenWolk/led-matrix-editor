"""Flatten a frame (background + layers) to a device-accurate RGB image (hass-free)."""

from __future__ import annotations

import base64
import io
import re
from itertools import groupby
from typing import Any

from PIL import Image, ImageDraw

from .encoding import (
    encode_pixels,
    rgb565_be_to_rgb,
    rgb_to_rgb565_be,
)
from .images import recolor, resize_image, target_size
from .mdi import normalize_name
from .model import PNG_PREFIX
from .svgpath import PathError, rasterize


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def decode_png(data_uri: str, size: tuple[int, int]) -> Image.Image:
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    if not data_uri.startswith(PNG_PREFIX):
        return layer
    with Image.open(io.BytesIO(base64.b64decode(data_uri[len(PNG_PREFIX) :]))) as im:
        layer.paste(im.convert("RGBA"), (0, 0))
    return layer


# Inline colour tags in a text layer: "[c=#ff0000]red[/c]" ("#f00" works too, tags can nest). A tag
# with a doubled bracket ("[[c=#f00]" or "[[/c]") is shown as plain text, with one bracket.
_TAG = re.compile(r"\[(\[?)(?:c=(#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3}))|(/c))\]")


def parse_colour_tags(text: str, default: str) -> tuple[str, list[str]]:
    """Strip the colour tags; return (plain text, "#rrggbb" colour of each plain character)."""
    plain: list[str] = []
    colours: list[str] = []
    stack = [default]

    def add(chunk: str) -> None:
        plain.append(chunk)
        colours.extend([stack[-1]] * len(chunk))

    pos = 0
    for m in _TAG.finditer(text):
        add(text[pos : m.start()])
        pos = m.end()
        if m.group(1):  # escaped: keep the tag as text, minus one bracket
            add(m.group(0)[1:])
        elif m.group(3):  # a closing tag with nothing open is ignored
            if len(stack) > 1:
                stack.pop()
        else:
            code = m.group(2).lower()
            if len(code) == 4:
                code = "#" + "".join(ch * 2 for ch in code[1:])
            stack.append(code)
    add(text[pos:])
    return "".join(plain), colours


def _fits(font, text: str, max_width: int, mode: str) -> bool:
    return font.getlength(text, mode=mode) <= max_width


def _break_word(font, text: str, start: int, end: int, max_width: int, mode: str) -> tuple[list[tuple[int, int]], int]:
    """Cut a word wider than the box by characters: (the full lines, where the rest of the word starts)."""
    spans = []
    while end - start > 1 and not _fits(font, text[start:end], max_width, mode):
        cut = end - start - 1
        while cut > 1 and not _fits(font, text[start : start + cut], max_width, mode):
            cut -= 1
        spans.append((start, start + cut))
        start += cut
    return spans, start


def _wrap_paragraph(font, text: str, base: int, end: int, max_width: int, mode: str) -> list[tuple[int, int]]:
    """Word-wrap text[base:end], which holds no newline."""
    spans: list[tuple[int, int]] = []
    cur: tuple[int, int] | None = None
    start = base
    for word in text[base:end].split(" "):
        stop = start + len(word)
        cand = (start, stop) if cur is None or cur[0] == cur[1] else (cur[0], stop)
        if _fits(font, text[cand[0] : cand[1]], max_width, mode):
            cur = cand
        else:
            if cur is not None and cur[1] > cur[0]:
                spans.append(cur)
            full, rest = _break_word(font, text, start, stop, max_width, mode)
            spans.extend(full)
            cur = (rest, stop)
        start = stop + 1
    spans.append(cur if cur is not None else (base, base))
    return spans


def _wrap(font, text: str, max_width: int | None, mode: str = "") -> list[tuple[int, int]]:
    """Split text into display lines; each line is a (start, end) slice of text.

    mode is the draw mode ("1" = crisp): hinted glyphs have other widths than anti-aliased ones.
    """
    spans: list[tuple[int, int]] = []
    base = 0
    for paragraph in text.split("\n"):
        end = base + len(paragraph)
        if max_width is None or not paragraph:
            spans.append((base, end))
        else:
            spans.extend(_wrap_paragraph(font, text, base, end, max_width, mode))
        base = end + 1
    return spans


def _offset(font, line: str, k: int, mode: str) -> float:
    """x of character k when the whole line is drawn at once (kerning with the previous character included)."""
    return font.getlength(line[: k + 1], mode=mode) - font.getlength(line[k], mode=mode) if k else 0.0


def _overshoot(font, lines: list[str], mode: str) -> tuple[int, int]:
    """Some fonts (pixel fonts at sizes off their native grid) draw glyphs a pixel or two outside the
    ascent/descent line box. (top, bottom) padding that keeps the ink inside the box."""
    ascent, descent = font.getmetrics()
    top_pad = bottom_pad = 0
    for line in filter(None, lines):
        _, top, _, bottom = font.getbbox(line, anchor="la", mode=mode)
        top_pad = max(top_pad, -top)
        bottom_pad = max(bottom_pad, bottom - (ascent + descent))
    return top_pad, bottom_pad


def _line_x(layer: dict, width: float) -> float:
    if layer["align"] == "center":
        return layer["x"] + (layer["w"] - width) / 2
    if layer["align"] == "right":
        return layer["x"] + layer["w"] - width
    return layer["x"]


def _block_y(layer: dict, box_h: int, total_h: int) -> int:
    if layer["valign"] == "middle":
        return layer["y"] + (box_h - total_h) // 2
    if layer["valign"] == "bottom":
        return layer["y"] + box_h - total_h
    return layer["y"]


def _draw_line(draw, font, line: str, colours: list[str], origin: tuple[int, int], mode: str) -> None:
    """One draw call per run of the same colour, placed by the width of the text before it."""
    x, y = origin
    k = 0
    for colour, run in groupby(colours[: len(line)]):
        j = k + len(list(run))
        if line[k:j].strip():
            draw.text((x + _offset(font, line, k, mode), y), line[k:j], font=font, fill=hex_to_rgb(colour) + (255,), anchor="la")
        k = j


def _lay_out(layer: dict, text: str, fonts) -> tuple:
    """(font, mode, colour of every character, line spans, lines, line height, top padding, total height)"""
    font = fonts.load(layer["font"], layer["size"])
    line_h = max(1, sum(font.getmetrics()) + layer["line_spacing"])
    text, char_colours = parse_colour_tags(text, layer["color"])
    mode = "L" if layer["antialias"] else "1"
    spans = _wrap(font, text, layer["w"] if layer["wrap"] else None, mode)
    lines = [text[a:b] for a, b in spans]
    pad_top, pad_bottom = _overshoot(font, lines, mode)
    return font, mode, char_colours, spans, lines, line_h, pad_top, pad_top + line_h * len(lines) + pad_bottom


def render_text_layer(
    layer: dict, text: str, fonts, size: tuple[int, int]
) -> tuple[Image.Image, list[int]]:
    """Draw one text layer on a transparent canvas; return (canvas, [x, y, w, h] of its box)."""
    font, mode, char_colours, spans, lines, line_h, pad_top, total_h = _lay_out(layer, text, fonts)
    box_h = layer["h"] or total_h
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.fontmode = mode
    y = _block_y(layer, box_h, total_h) + pad_top
    for (a, _), line in zip(spans, lines):
        if line:
            x = round(_line_x(layer, font.getlength(line, mode=mode)))
            _draw_line(draw, font, line, char_colours[a:], (x, y), mode)
        y += line_h
    return canvas, [layer["x"], layer["y"], layer["w"], box_h]


def find_image(layer: dict, path: str, images, warnings: dict[str, str], used: dict[str, str]):
    """(file drawn, its picture) for an image layer, the fallback if needed; None if there is neither."""
    if images is None:
        return None
    im = images.load(path)
    chosen = path
    if im is None and layer["fallback"]:
        im = images.load(layer["fallback"])
        if im is not None:
            chosen = layer["fallback"]
            warnings[layer["id"]] = f"image {path!r} not found, used fallback {chosen!r}"
    if im is None:
        warnings[layer["id"]] = f"image {path!r} not found, layer left out"
        return None
    used[layer["id"]] = chosen
    return chosen, im


def fit_image(layer: dict, im: Image.Image) -> Image.Image:
    """A picture recoloured and resized as the image layer asks."""
    im = recolor(im, layer["recolor"], layer["tolerance"])
    target = target_size(im.width, im.height, layer["fit"], layer["scale"], layer["w"], layer["h"])
    return resize_image(im, target, layer["resize"] == "smooth")


def render_image_layer(
    layer: dict, path: str, images, size: tuple[int, int], warnings: dict[str, str], used: dict[str, str]
) -> tuple[Image.Image, list[int]] | None:
    """Draw one image layer on a transparent canvas; (canvas, [x, y, w, h]) or None if nothing to draw."""
    found = find_image(layer, path, images, warnings, used)
    if found is None:
        return None
    im = fit_image(layer, found[1])
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    canvas.paste(im, (layer["x"], layer["y"]))
    return canvas, [layer["x"], layer["y"], im.width, im.height]


def render_icon_layer(
    layer: dict, name: str, mdi, size: tuple[int, int], warnings: dict[str, str], used: dict[str, str]
) -> tuple[Image.Image, list[int]] | None:
    """Draw a Material Design icon (a single-colour glyph) on a transparent canvas."""
    if mdi is None:
        return None
    path = mdi.path(name)
    chosen = name
    if path is None and layer["fallback"]:
        path = mdi.path(layer["fallback"])
        if path is not None:
            chosen = layer["fallback"]
            warnings[layer["id"]] = f"icon {name!r} not found, used fallback {chosen!r}"
    if path is None:
        warnings[layer["id"]] = (
            f"icon {name!r} not found, layer left out" if mdi.available else "Material icons are not available here"
        )
        return None
    try:
        mask = rasterize(path, layer["size"])
    except PathError as err:
        warnings[layer["id"]] = f"icon {chosen!r} cannot be drawn ({err})"
        return None
    if not layer["antialias"]:
        mask = mask.point(lambda a: 255 if a >= 128 else 0)
    used[layer["id"]] = "mdi:" + (normalize_name(chosen) or chosen)
    glyph = Image.new("RGBA", mask.size, hex_to_rgb(layer["color"]) + (255,))
    glyph.putalpha(mask)
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    canvas.paste(glyph, (layer["x"], layer["y"]))
    return canvas, [layer["x"], layer["y"], layer["size"], layer["size"]]


MAX_SPRITE = (8192, 1024)  # a moving text can be far wider than the display
_MARGIN = 8


def _text_sprite(layer: dict, text: str, fonts) -> tuple[Image.Image, tuple[int, int]]:
    """A text layer drawn whole, however far it reaches outside its box and the display."""
    font, mode, _, _, lines, _, _, total_h = _lay_out(layer, text, fonts)
    at_zero = {**layer, "x": 0, "y": 0}
    widths = [font.getlength(line, mode=mode) for line in lines] or [0]
    lefts = [_line_x(at_zero, w) for w in widths]
    left = int(min(lefts)) - _MARGIN
    top = _block_y(at_zero, layer["h"] or total_h, total_h) - _MARGIN
    right = int(max(x + w for x, w in zip(lefts, widths))) + _MARGIN
    size = (min(MAX_SPRITE[0], right - left), min(MAX_SPRITE[1], total_h + 2 * _MARGIN))
    canvas, _ = render_text_layer({**layer, "x": -left, "y": -top}, text, fonts, size)
    return canvas, (layer["x"] + left, layer["y"] + top)


def _whole_layer(
    layer: dict, texts: dict[str, str], fonts, size: tuple[int, int], images, mdi,
    warnings: dict[str, str], used: dict[str, str],
) -> tuple[Image.Image, tuple[int, int]] | None:
    """A layer's content uncut by the display, and where its corner goes."""
    kind = layer["type"]
    if kind == "text":
        return _text_sprite(layer, texts.get(layer["id"], layer["text"]), fonts)
    if kind == "pixels":
        return decode_png(layer["png"], size), (0, 0)
    if kind == "image":
        found = find_image(layer, texts.get(layer["id"], layer["path"]), images, warnings, used)
        return (fit_image(layer, found[1]), (layer["x"], layer["y"])) if found else None
    square = (layer["size"], layer["size"])
    drawn = render_icon_layer({**layer, "x": 0, "y": 0}, texts.get(layer["id"], layer["icon"]), mdi, square, warnings, used)
    return (drawn[0], (layer["x"], layer["y"])) if drawn else None


def layer_sprite(
    layer: dict, texts: dict[str, str], fonts, size: tuple[int, int], images, mdi,
    warnings: dict[str, str], used: dict[str, str],
) -> tuple[Image.Image, tuple[int, int]] | None:
    """What a layer draws, cut to its visible pixels, with the position of that picture; None if empty."""
    whole = _whole_layer(layer, texts, fonts, size, images, mdi, warnings, used)
    if whole is None:
        return None
    picture, (x, y) = whole
    box = picture.getchannel("A").getbbox()
    if box is None:
        return None
    return picture.crop(box), (x + box[0], y + box[1])


def draw_layer(
    layer: dict, texts: dict[str, str], fonts, size: tuple[int, int], images, mdi,
    warnings: dict[str, str], used: dict[str, str],
) -> tuple[Image.Image, list[int] | None] | None:
    """One visible layer as (canvas, box); a pixel layer has no box. None if there is nothing to draw."""
    kind = layer["type"]
    if kind == "pixels":
        return decode_png(layer["png"], size), None
    if kind == "text":
        return render_text_layer(layer, texts.get(layer["id"], layer["text"]), fonts, size)
    if kind == "icon":
        return render_icon_layer(layer, texts.get(layer["id"], layer["icon"]), mdi, size, warnings, used)
    if kind == "image":
        return render_image_layer(layer, texts.get(layer["id"], layer["path"]), images, size, warnings, used)
    return None


def render_frame(
    frame: dict,
    texts: dict[str, str],
    fonts,
    size: tuple[int, int],
    images=None,
    warnings: dict[str, str] | None = None,
    used: dict[str, str] | None = None,
    mdi=None,
) -> tuple[Image.Image, dict[str, list[int]]]:
    """Return (RGB image at full 8-bit precision, layer id -> box).

    ``warnings`` / ``used`` are optional out-parameters: image problems per layer id, and the image
    path finally used (after the fallback) per layer id."""
    warnings = {} if warnings is None else warnings
    used = {} if used is None else used
    img = Image.new("RGBA", size, hex_to_rgb(frame["background"]) + (255,))
    boxes: dict[str, list[int]] = {}
    for layer in frame["layers"]:
        drawn = draw_layer(layer, texts, fonts, size, images, mdi, warnings, used) if layer["visible"] else None
        if drawn:
            canvas, box = drawn
            if box:
                boxes[layer["id"]] = box
            img.alpha_composite(canvas)
    return img.convert("RGB"), boxes


def to_raw565(img: Image.Image) -> bytes:
    return rgb_to_rgb565_be(img.convert("RGB").tobytes())


def device_view(raw565: bytes, size: tuple[int, int]) -> Image.Image:
    """What the panel actually shows for these RGB565 bytes (WYSIWYG preview)."""
    return Image.frombytes("RGB", size, rgb565_be_to_rgb(raw565))


def png_data_uri(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return PNG_PREFIX + base64.b64encode(buf.getvalue()).decode()


def encode_frame_for_device(img: Image.Image) -> tuple[bytes, int, bytes]:
    """(raw565, encoding, payload)"""
    raw = to_raw565(img)
    enc, payload = encode_pixels(raw)
    return raw, enc, payload


def render_for_preview(
    frame: dict, texts: dict[str, str], fonts, size: tuple[int, int], images=None, mdi=None
) -> dict[str, Any]:
    warnings: dict[str, str] = {}
    used: dict[str, str] = {}
    img, boxes = render_frame(frame, texts, fonts, size, images, warnings, used, mdi)
    raw = to_raw565(img)
    return {"png": png_data_uri(device_view(raw, size)), "boxes": boxes, "image_warnings": warnings, "used": used}
