"""Image files for image layers: safe lookup, palette extraction and recolouring (hass-free).

Images live in one folder (``<config>/led_playlist/images``). A layer refers to them by a relative
path, which may come out of a Home Assistant template, so every lookup is confined to that folder.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
import shutil
import threading
from pathlib import Path

from PIL import Image

_LOGGER = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".png", ".gif", ".jpg", ".jpeg", ".bmp", ".webp"}
MAX_IMAGE_SIDE = 512
MAX_UPLOAD_BYTES = 1_000_000
MAX_LISTED = 2000
_SEGMENT_RE = re.compile(r"^[A-Za-z0-9()][A-Za-z0-9 ()._-]*$")

# Colour roles used by the bundled weather icons. Each part of an icon has its own flat colour, so
# "recolour" can change the sun without touching the cloud.
WEATHER_ROLES = {
    "sun": "#ffc800",
    "cloud": "#b4bec8",
    "rain": "#2878ff",
    "snow": "#ffffff",
    "bolt": "#ff7800",
    "moon": "#dcdc96",
    "wind": "#50c8c8",
    "alert": "#ff3c3c",
}


# SHA-256 of the first version of the bundled weather icons (before they were redrawn). A file in the
# user's images folder that still matches one of these is an untouched copy, so it can be upgraded.
SUPERSEDED_BUNDLED_ICONS = frozenset({
    "2bc8e5c4da94de7a9a8e2fa53191cd5f91f14ddac8c6bbcdefad58c6b9ce6e4f",
    "50b347c54a6020445e3cacad51149cb6fd8b6220546af27707346ca6f0451950",
    "dde8550a6ba7cb039fd8b7ea9e7377a31d220c2c018a8a802b6947d374798900",
    "e9b814c7827911a2f656adcf2936be89f3aab9825de2a5fa58ea5ee9a12801ee",
    "48de66bd5ca5975bb6555fdc1577320b974ff526921aceadc8ed0fa0b746437b",
    "5eef6698819385e3126033f73d493037ebe3f77fc2d8d6379989978533141bbc",
    "8cd3b367fd2b11305183d423d8e6c495b6ec1defa935648be2740ac3b0fa6de7",
    "3742f2563a2f4315ac886e509ada0c2dfd154484b18d397eb86dadd5799c711d",
    "d4f6b5e7a413679025b529ee426722c631d72d61eb9ac52ece2e994eaff34a56",
    "2fba1c6763dca568a7d1d6d9fa25d91d61a5e7859901c0e5db97be57da7b494f",
    "768c91e276f98351adffad15f9b2aeb11d1e6bb8071e4b7960dbddbf824567e9",
    "4e085b53341dec5e9a869a1ca9f63558df3c7fae174b7d77bedac7f307136da4",
    "aa7ebe38aa5c0cf2b597795825d2155def2d5781eed0600fda70ccb0c8a03b0f",
    "1cb8edbcfa72525434ed6fdd29149fb014ed7e52044f8640a8c22fd9d790475c",
    "be36973d8042d651b57452b43b95839804cfccc64cc05e1212b257bef5b34b29",
    "bfc5bd3370d2206e790452e3bb4b4f1c905b7409d2d6435d26c6956d5ebc315a",
})


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{r:02x}{g:02x}{b:02x}"


def recolor(
    im: Image.Image, mapping: dict[str, str], tolerance: int = 40, crisp: bool = True
) -> Image.Image:
    """Replace colours: every pixel within ``tolerance`` (RGB distance) of a source colour takes the
    target colour of its *nearest* source colour. Anti-aliased edge pixels therefore snap to the part
    they belong to. With ``crisp`` the alpha is also thresholded (LED panels have no half-lit pixels).
    """
    rules = [(hex_to_rgb(k), hex_to_rgb(v)) for k, v in mapping.items()]
    limit = tolerance * tolerance
    im = im.convert("RGBA")
    data = im.tobytes()
    lut: dict[bytes, bytes] = {}
    for _count, (r, g, b, a) in im.getcolors(im.width * im.height) or []:
        alpha = (255 if a >= 128 else 0) if crisp else a
        if alpha == 0:
            out = (0, 0, 0, 0)
        else:
            out = (r, g, b, alpha)
            best = limit + 1
            for (sr, sg, sb), (tr, tg, tb) in rules:
                d = (r - sr) ** 2 + (g - sg) ** 2 + (b - sb) ** 2
                if d <= limit and d < best:
                    best = d
                    out = (tr, tg, tb, alpha)
        lut[bytes((r, g, b, a))] = bytes(out)
    flat = b"".join(lut[data[i : i + 4]] for i in range(0, len(data), 4))
    return Image.frombytes("RGBA", im.size, flat)


MAX_TARGET_SIDE = 1024


def target_size(iw: int, ih: int, fit: str, scale: float, w: int, h: int) -> tuple[int, int]:
    """Size an ``iw`` x ``ih`` image is drawn at.

    fit "scale": both sides times ``scale``; "width" / "height": that side is ``w`` / ``h`` pixels and the
    other keeps the aspect ratio; "exact": ``w`` x ``h`` (may stretch). Never below 1 px or above 1024 px.
    """
    if fit == "width":
        tw, th = w, ih * w / iw
    elif fit == "height":
        tw, th = iw * h / ih, h
    elif fit == "exact":
        tw, th = w, h
    else:
        tw, th = iw * scale, ih * scale
    clamp = lambda v: max(1, min(MAX_TARGET_SIDE, round(v)))  # noqa: E731
    return clamp(tw), clamp(th)


def resize_image(im: Image.Image, size: tuple[int, int], smooth: bool) -> Image.Image:
    """Crisp: nearest neighbour (blocky, no new colours). Smooth: Hamming when shrinking, bilinear when
    enlarging (blends colours; both avoid the over/undershoot ringing of Lanczos/bicubic on flat art).
    The alpha is thresholded again because the panel has no half-lit pixels."""
    if size == im.size:
        return im
    if not smooth:
        return im.resize(size, Image.Resampling.NEAREST)
    shrinking = size[0] * size[1] < im.width * im.height
    out = im.resize(size, Image.Resampling.HAMMING if shrinking else Image.Resampling.BILINEAR)
    out.putalpha(out.getchannel("A").point(lambda a: 255 if a >= 128 else 0))
    return out


def scale_nearest(im: Image.Image, factor: int) -> Image.Image:
    if factor <= 1:
        return im
    return im.resize((im.width * factor, im.height * factor), Image.Resampling.NEAREST)


class ImageStore:
    """Images below ``root``, addressed by relative POSIX path (``weather/sunny.png``)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._cache: dict[tuple[str, int], Image.Image] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------- lookup
    def resolve(self, rel: object) -> Path | None:
        """Map a relative path to a file inside the images folder, else None (never raises)."""
        if not isinstance(rel, str):
            return None
        rel = rel.strip()
        if not rel or len(rel) > 240 or rel.startswith(("/", "\\")) or "\\" in rel:
            return None
        parts = rel.split("/")
        if any(not _SEGMENT_RE.match(p) or p in (".", "..") or ".." in p for p in parts):
            return None
        if Path(rel).suffix.lower() not in IMAGE_EXTENSIONS:
            return None
        try:
            root = self.root.resolve()
            path = (root / rel).resolve()  # resolves symlinks too
        except OSError:
            return None
        if not path.is_relative_to(root) or not path.is_file():
            return None
        return path

    def load(self, rel: object) -> Image.Image | None:
        """RGBA image (first frame for animations), or None if missing / unreadable / too large."""
        path = self.resolve(rel)
        if path is None:
            return None
        try:
            key = (str(path), path.stat().st_mtime_ns)
        except OSError:
            return None
        with self._lock:
            cached = self._cache.get(key)
        if cached is not None:
            return cached.copy()
        try:
            with Image.open(path) as im:
                if im.width > MAX_IMAGE_SIDE or im.height > MAX_IMAGE_SIDE:
                    _LOGGER.warning("Image %s is larger than %d px, ignoring it", rel, MAX_IMAGE_SIDE)
                    return None
                rgba = im.convert("RGBA")
        except Exception:  # noqa: BLE001 - unreadable / corrupt image
            _LOGGER.warning("Cannot read image %s", rel)
            return None
        with self._lock:
            if len(self._cache) > 256:
                self._cache.clear()
            self._cache[key] = rgba
        return rgba.copy()

    # ------------------------------------------------------------- listing
    def list(self) -> list[dict]:
        out: list[dict] = []
        if not self.root.is_dir():
            return out
        for path in sorted(self.root.rglob("*")):
            if len(out) >= MAX_LISTED:
                break
            if path.suffix.lower() not in IMAGE_EXTENSIONS or not path.is_file():
                continue
            rel = path.relative_to(self.root).as_posix()
            if self.resolve(rel) is None:
                continue
            try:
                with Image.open(path) as im:
                    out.append({"id": rel, "w": im.width, "h": im.height})
            except Exception:  # noqa: BLE001
                continue
        return out

    def palette(self, rel: object, limit: int = 12) -> list[str]:
        """Opaque colours of an image, most frequent first."""
        im = self.load(rel)
        if im is None:
            return []
        counts: dict[tuple[int, int, int], int] = {}
        for count, (r, g, b, a) in im.getcolors(im.width * im.height) or []:
            if a >= 128:
                counts[(r, g, b)] = counts.get((r, g, b), 0) + count
        ranked = sorted(counts.items(), key=lambda kv: -kv[1])[:limit]
        return [rgb_to_hex(*c) for c, _ in ranked]

    # ------------------------------------------------------------- writing
    def save_upload(self, name: str, data: bytes) -> str:
        """Validate and store an uploaded image. Returns its relative path. Raises ValueError."""
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError("image too large (max 1 MB)")
        name = name.strip().lstrip("/")
        parts = name.split("/")
        if (
            not name
            or len(name) > 200
            or any(not _SEGMENT_RE.match(p) or ".." in p for p in parts)
            or Path(name).suffix.lower() not in IMAGE_EXTENSIONS
        ):
            raise ValueError("invalid file name (letters, digits, space . _ - ( ) and / only)")
        try:
            with Image.open(io.BytesIO(data)) as im:
                if im.width > MAX_IMAGE_SIDE or im.height > MAX_IMAGE_SIDE:
                    raise ValueError(f"image larger than {MAX_IMAGE_SIDE}x{MAX_IMAGE_SIDE}")
                im.load()
        except ValueError:
            raise
        except Exception as err:  # noqa: BLE001
            raise ValueError("not a readable image") from err
        root = self.root.resolve()
        target = (root / name).resolve()
        if not target.is_relative_to(root):
            raise ValueError("invalid file name")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target.relative_to(root).as_posix()

    def install_folder(self, source: Path, subdir: str) -> tuple[int, int]:
        """Copy bundled PNGs into ``root/subdir``. Returns (added, updated).

        Files you may have edited are never overwritten: an existing file is only replaced when it is
        byte-identical to an older bundled version (see SUPERSEDED_BUNDLED_ICONS).
        """
        dest = self.root / subdir
        dest.mkdir(parents=True, exist_ok=True)
        added = updated = 0
        for src in sorted(source.glob("*.png")):
            target = dest / src.name
            if not target.exists():
                shutil.copyfile(src, target)
                added += 1
            elif (
                hashlib.sha256(target.read_bytes()).hexdigest() in SUPERSEDED_BUNDLED_ICONS
                and target.read_bytes() != src.read_bytes()
            ):
                shutil.copyfile(src, target)
                updated += 1
        return added, updated
