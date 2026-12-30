"""Turn an animated image (GIF, animated WebP / PNG) into playlist frames (hass-free).

The result is ordinary frames with one pixel layer each, so everything else (editing, preview, publishing,
the firmware) works as for frames drawn by hand.
"""

from __future__ import annotations

import base64
import io
from typing import Any

from PIL import Image, ImageEnhance, ImageOps

from .encoding import HEADER_BYTES, MIN_DURATION_MS, encode_pixels
from .images import MAX_IMAGE_PIXELS
from .model import MAX_DURATION_MS, MAX_UI_FRAMES, PNG_PREFIX, _choice, _color, _int, new_id
from .renderer import device_view, hex_to_rgb, to_raw565

MAX_SOURCE_FRAMES = 2000
MAX_DECODED_PIXELS = 500_000_000  # all source frames together: bounds the time a conversion can take
MAX_PNG_TOTAL = 3_000_000  # characters; the editor saves the whole playlist in one websocket message
FLASH_PLAYLIST_BYTES = 0x100000 - 0x1000  # "playlist" partition of the firmware minus its header sector
FLASH_RECORD_BYTES = 12  # per frame, next to the pixel data


def _frame_ms(value: Any) -> int:
    """Time every frame is shown, or 0 to keep the times of the animation."""
    ms = _int(value, 0, 0, MAX_DURATION_MS)
    return max(MIN_DURATION_MS, ms) if ms else 0


def normalize_options(raw: Any) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    return {
        "fit": _choice(raw.get("fit"), ("crop", "contain", "stretch"), "crop"),
        "focus_x": _int(raw.get("focus_x"), 50, 0, 100),
        "focus_y": _int(raw.get("focus_y"), 50, 0, 100),
        "background": _color(raw.get("background"), "#000000"),
        "resize": _choice(raw.get("resize"), ("smooth", "crisp"), "smooth"),
        "first": _int(raw.get("first"), 1, 1, MAX_SOURCE_FRAMES),
        "last": _int(raw.get("last"), 0, 0, MAX_SOURCE_FRAMES),  # 0 = to the end
        "every": _int(raw.get("every"), 1, 1, 50),
        "frame_ms": _frame_ms(raw.get("frame_ms")),
        "colors": _int(raw.get("colors"), 0, 0, 256),  # 0 = all
        "brightness": _int(raw.get("brightness"), 100, 20, 300),
        "contrast": _int(raw.get("contrast"), 100, 20, 300),
        "saturation": _int(raw.get("saturation"), 100, 0, 300),
    }


def _at_panel_size(im: Image.Image, size: tuple[int, int], opt: dict) -> Image.Image:
    """The current picture of ``im`` on the chosen background, framed for the panel."""
    method = Image.Resampling.HAMMING if opt["resize"] == "smooth" else Image.Resampling.NEAREST
    background = hex_to_rgb(opt["background"])
    frame = Image.new("RGBA", im.size, background + (255,))
    frame.alpha_composite(im.convert("RGBA"))
    frame = frame.convert("RGB")
    if opt["fit"] == "stretch":
        return frame.resize(size, method)
    if opt["fit"] == "crop":
        return ImageOps.fit(frame, size, method, centering=(opt["focus_x"] / 100, opt["focus_y"] / 100))
    shrunk = ImageOps.contain(frame, size, method)
    bordered = Image.new("RGB", size, background)
    bordered.paste(shrunk, ((size[0] - shrunk.width) // 2, (size[1] - shrunk.height) // 2))
    return bordered


def _read(im: Image.Image, size: tuple[int, int], opt: dict) -> tuple[list[tuple[Image.Image, int]], dict]:
    width, height = im.size
    count = getattr(im, "n_frames", 1)
    if count > MAX_SOURCE_FRAMES or width * height > MAX_IMAGE_PIXELS or width * height * count > MAX_DECODED_PIXELS:
        raise ValueError(f"animation too big ({count} frames of {width}x{height})")
    first = min(opt["first"], count) - 1
    last = min(opt["last"] or count, count) - 1
    kept: list[tuple[Image.Image, int]] = []
    total_ms = 0
    times: set[int] = set()  # the display times found in the animation
    for index in range(count):
        im.seek(index)
        im.load()
        ms = im.info.get("duration") or 0
        ms = 100 if ms <= 10 else ms  # what browsers do with "as fast as possible"
        total_ms += ms
        times.add(ms)
        if not first <= index <= last:
            continue
        if (index - first) % opt["every"]:
            frame, so_far = kept[-1]
            kept[-1] = frame, so_far + ms  # a skipped frame's time goes to the one kept
            continue
        kept.append((_at_panel_size(im, size, opt), ms))
        if len(kept) > MAX_UI_FRAMES * 4:  # merging may still shorten the list, but not by this much
            break
    return kept, {
        "width": width, "height": height, "frames": count, "duration_ms": total_ms,
        "frame_ms": [min(times), max(times)],
    }


def _decode(source, size: tuple[int, int], opt: dict) -> tuple[list[tuple[Image.Image, int]], dict]:
    """The selected source frames, already at panel size, with their display times in ms."""
    try:
        with Image.open(source) as im:
            kept, info = _read(im, size, opt)
    except ValueError:
        raise
    except Exception as err:  # noqa: BLE001 - unreadable / corrupt file
        raise ValueError("not a readable image") from err
    if not kept:
        raise ValueError("no frames in that range")
    return kept, info


def _adjust(frames: list[Image.Image], opt: dict) -> list[Image.Image]:
    for key, enhancer in (
        ("brightness", ImageEnhance.Brightness),
        ("contrast", ImageEnhance.Contrast),
        ("saturation", ImageEnhance.Color),
    ):
        if opt[key] != 100:
            frames = [enhancer(f).enhance(opt[key] / 100) for f in frames]
    if opt["colors"] >= 2:
        # one palette for the whole animation, taken from all of it, so colours do not flicker between frames
        w, h = frames[0].size
        sheet = Image.new("RGB", (w, h * len(frames)))
        for i, f in enumerate(frames):
            sheet.paste(f, (0, i * h))
        # median cut alone goes by pixel count and drops small areas of their own colour (a red mouth on a blue
        # picture); the k-means passes move the palette to where the colours really are
        palette = sheet.quantize(opt["colors"], method=Image.Quantize.MEDIANCUT, kmeans=3, dither=Image.Dither.NONE)
        frames = [f.quantize(palette=palette, dither=Image.Dither.NONE).convert("RGB") for f in frames]
    return frames


def convert(source, size: tuple[int, int], options: Any = None) -> dict:
    """``source`` (path or file object) as frames for a ``size`` panel.

    Returns {"frames": [...], "source": {...}, "stats": {...}}. Raises ValueError with a message for the user.
    """
    opt = normalize_options(options)
    kept, info = _decode(source, size, opt)
    pictures = _adjust([f for f, _ in kept], opt)

    # What the panel receives. Then: frames too short for it, or identical to the one before, are merged.
    shots: list[list] = []  # [raw565, ms]
    for picture, (_, ms) in zip(pictures, kept):
        raw = to_raw565(picture)
        ms = opt["frame_ms"] or ms
        if shots and (raw == shots[-1][0] or shots[-1][1] < MIN_DURATION_MS):
            shots[-1][1] += ms  # a too short shot swallows the next one, so the animation keeps its speed
        else:
            shots.append([raw, ms])
    if len(shots) > 1 and shots[-1][1] < MIN_DURATION_MS:
        shots[-2][1] += shots.pop()[1]
    if len(shots) > MAX_UI_FRAMES:
        raise ValueError(
            f"{len(shots)} frames, a playlist takes {MAX_UI_FRAMES}: keep every 2nd frame or more, or a shorter range"
        )

    frames, sent, stored, chars = [], 0, 0, 0
    for i, (raw, ms) in enumerate(shots):
        buf = io.BytesIO()
        device_view(raw, size).save(buf, "PNG", optimize=True)
        png = PNG_PREFIX + base64.b64encode(buf.getvalue()).decode()
        chars += len(png)
        payload = len(encode_pixels(raw)[1])
        sent += HEADER_BYTES + payload
        stored += FLASH_RECORD_BYTES + payload
        frames.append(
            {
                "id": new_id(),
                "name": f"GIF {i + 1}",
                "duration_ms": max(MIN_DURATION_MS, min(MAX_DURATION_MS, round(ms))),
                "background": "#000000",
                "layers": [{"id": new_id(), "type": "pixels", "name": "GIF", "visible": True, "png": png}],
            }
        )
    if chars > MAX_PNG_TOTAL:
        raise ValueError("too much picture data for the editor: keep fewer frames or use fewer colours")
    return {
        "frames": frames,
        "source": info,
        "stats": {
            "frames": len(frames),
            "duration_ms": sum(f["duration_ms"] for f in frames),
            "bytes": sent,
            "flash_bytes": stored,
            "flash_limit": FLASH_PLAYLIST_BYTES,
            "fits_flash": stored <= FLASH_PLAYLIST_BYTES,
        },
    }
