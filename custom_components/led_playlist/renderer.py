"""Flatten a frame (background + layers) to a device-accurate RGB image (hass-free)."""

from __future__ import annotations

import base64
import io
import re
from typing import Any

from PIL import Image, ImageDraw

from .encoding import (
    encode_pixels,
    rgb565_be_to_rgb,
    rgb_to_rgb565_be,
)
from .images import recolor, resize_image, target_size
from .mdi import normalize_name
from .svgpath import PathError, rasterize
from .model import PNG_PREFIX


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


def _wrap(font, text: str, max_width: int | None, mode: str = "") -> list[tuple[int, int]]:
    """Split text into display lines; each line is a (start, end) slice of text.

    mode is the draw mode ("1" = crisp): hinted glyphs have other widths than anti-aliased ones.
    """
    spans: list[tuple[int, int]] = []
    pos = 0
    for paragraph in text.split("\n"):
        base = pos
        pos += len(paragraph) + 1
        if max_width is None or not paragraph:
            spans.append((base, base + len(paragraph)))
            continue
        cur: tuple[int, int] | None = None
        word_at = base
        for word in paragraph.split(" "):
            ws, we = word_at, word_at + len(word)
            word_at = we + 1
            cand = (ws, we) if cur is None or cur[0] == cur[1] else (cur[0], we)
            if font.getlength(text[cand[0] : cand[1]], mode=mode) <= max_width:
                cur = cand
                continue
            if cur is not None and cur[1] > cur[0]:
                spans.append(cur)
            # a single word wider than the box: break it by characters
            while we - ws > 1 and font.getlength(text[ws:we], mode=mode) > max_width:
                cut = we - ws - 1
                while cut > 1 and font.getlength(text[ws : ws + cut], mode=mode) > max_width:
                    cut -= 1
                spans.append((ws, ws + cut))
                ws += cut
            cur = (ws, we)
        spans.append(cur if cur is not None else (base, base))
    return spans


def _offset(font, line: str, k: int, mode: str) -> float:
    """x of character k when the whole line is drawn at once (kerning with the previous character included)."""
    return font.getlength(line[: k + 1], mode=mode) - font.getlength(line[k], mode=mode) if k else 0.0


def render_text_layer(
    layer: dict, text: str, fonts, size: tuple[int, int]
) -> tuple[Image.Image, list[int]]:
    """Draw one text layer on a transparent canvas; return (canvas, [x, y, w, h] of its box)."""
    font = fonts.load(layer["font"], layer["size"])
    ascent, descent = font.getmetrics()
    line_h = max(1, ascent + descent + layer["line_spacing"])
    box_w = layer["w"]
    text, char_colours = parse_colour_tags(text, layer["color"])
    mode = "L" if layer["antialias"] else "1"
    spans = _wrap(font, text, box_w if layer["wrap"] else None, mode)
    lines = [text[a:b] for a, b in spans]
    # Some fonts (pixel fonts at sizes off their native grid) draw glyphs a pixel or two outside the
    # ascent/descent line box. Pad the layout by that overshoot so the ink stays inside the box.
    pad_top = pad_bottom = 0
    for line in (ln for ln in lines if ln):
        _, top, _, bottom = font.getbbox(line, anchor="la", mode=mode)
        pad_top = max(pad_top, -top)
        pad_bottom = max(pad_bottom, bottom - (ascent + descent))
    total_h = pad_top + line_h * len(lines) + pad_bottom
    box_h = layer["h"] or total_h
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.fontmode = "L" if layer["antialias"] else "1"
    if layer["valign"] == "middle":
        y = layer["y"] + (box_h - total_h) // 2
    elif layer["valign"] == "bottom":
        y = layer["y"] + box_h - total_h
    else:
        y = layer["y"]
    y += pad_top
    for (a, b), line in zip(spans, lines):
        if line:
            width = font.getlength(line, mode=mode)
            if layer["align"] == "center":
                x = layer["x"] + (box_w - width) / 2
            elif layer["align"] == "right":
                x = layer["x"] + box_w - width
            else:
                x = layer["x"]
            # one draw call per run of the same colour, placed by the width of the text before it
            x0 = round(x)
            k = 0
            while k < len(line):
                colour = char_colours[a + k]
                j = k
                while j < len(line) and char_colours[a + j] == colour:
                    j += 1
                if line[k:j].strip():
                    draw.text(
                        (x0 + _offset(font, line, k, mode), y), line[k:j], font=font,
                        fill=hex_to_rgb(colour) + (255,), anchor="la",
                    )
                k = j
        y += line_h
    return canvas, [layer["x"], layer["y"], box_w, box_h]


def render_image_layer(
    layer: dict, path: str, images, size: tuple[int, int], warnings: dict[str, str], used: dict[str, str]
) -> tuple[Image.Image, list[int]] | None:
    """Draw one image layer on a transparent canvas; (canvas, [x, y, w, h]) or None if nothing to draw."""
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
    im = recolor(im, layer["recolor"], layer["tolerance"])
    target = target_size(im.width, im.height, layer["fit"], layer["scale"], layer["w"], layer["h"])
    im = resize_image(im, target, layer["resize"] == "smooth")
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
        if not layer["visible"]:
            continue
        if layer["type"] == "pixels":
            img.alpha_composite(decode_png(layer["png"], size))
        elif layer["type"] == "text":
            text = texts.get(layer["id"], layer["text"])
            canvas, box = render_text_layer(layer, text, fonts, size)
            boxes[layer["id"]] = box
            img.alpha_composite(canvas)
        elif layer["type"] == "icon":
            result = render_icon_layer(layer, texts.get(layer["id"], layer["icon"]), mdi, size, warnings, used)
            if result:
                canvas, box = result
                boxes[layer["id"]] = box
                img.alpha_composite(canvas)
        elif layer["type"] == "image":
            result = render_image_layer(layer, texts.get(layer["id"], layer["path"]), images, size, warnings, used)
            if result:
                canvas, box = result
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
