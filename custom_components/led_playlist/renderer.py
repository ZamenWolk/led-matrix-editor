"""Flatten a frame (background + layers) to a device-accurate RGB image (hass-free)."""

from __future__ import annotations

import base64
import io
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


def _wrap(font, text: str, max_width: int | None) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if max_width is None or not paragraph:
            lines.append(paragraph)
            continue
        current = ""
        for word in paragraph.split(" "):
            candidate = word if not current else f"{current} {word}"
            if font.getlength(candidate) <= max_width:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            # a single word wider than the box: break it by characters
            while font.getlength(word) > max_width and len(word) > 1:
                cut = len(word) - 1
                while cut > 1 and font.getlength(word[:cut]) > max_width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        lines.append(current)
    return lines


def render_text_layer(
    layer: dict, text: str, fonts, size: tuple[int, int]
) -> tuple[Image.Image, list[int]]:
    """Draw one text layer on a transparent canvas; return (canvas, [x, y, w, h] of its box)."""
    font = fonts.load(layer["font"], layer["size"])
    ascent, descent = font.getmetrics()
    line_h = max(1, ascent + descent + layer["line_spacing"])
    box_w = layer["w"]
    lines = _wrap(font, text, box_w if layer["wrap"] else None)
    # Some fonts (pixel fonts at sizes off their native grid) draw glyphs a pixel or two outside the
    # ascent/descent line box. Pad the layout by that overshoot so the ink stays inside the box.
    pad_top = pad_bottom = 0
    for line in (ln for ln in lines if ln):
        _, top, _, bottom = font.getbbox(line, anchor="la")
        pad_top = max(pad_top, -top)
        pad_bottom = max(pad_bottom, bottom - (ascent + descent))
    total_h = pad_top + line_h * len(lines) + pad_bottom
    box_h = layer["h"] or total_h
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.fontmode = "L" if layer["antialias"] else "1"
    fill = hex_to_rgb(layer["color"]) + (255,)
    if layer["valign"] == "middle":
        y = layer["y"] + (box_h - total_h) // 2
    elif layer["valign"] == "bottom":
        y = layer["y"] + box_h - total_h
    else:
        y = layer["y"]
    y += pad_top
    for line in lines:
        if line:
            width = font.getlength(line)
            if layer["align"] == "center":
                x = layer["x"] + (box_w - width) / 2
            elif layer["align"] == "right":
                x = layer["x"] + box_w - width
            else:
                x = layer["x"]
            draw.text((round(x), y), line, font=font, fill=fill, anchor="la")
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
