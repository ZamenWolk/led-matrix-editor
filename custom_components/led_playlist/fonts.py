"""Font registry: fonts you copy to the config folder + fonts downloaded from Google Fonts (hass-free)."""

from __future__ import annotations

import asyncio
import logging
import re
import threading
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from PIL import ImageFont

_LOGGER = logging.getLogger(__name__)

FONT_EXTENSIONS = {".ttf", ".otf"}
GOOGLE_SUBDIR = "google"
MAX_FONT_BYTES = 8 * 1024 * 1024
_FAMILY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ]{0,60}$")
# Google serves TrueType (not woff2) to clients it doesn't recognise as a modern browser.
_CSS_UA = "curl/8.0"


class FontRegistry:
    """Maps stable font ids (``fonts:google/Roboto-400.ttf``) to files and caches loaded fonts."""

    def __init__(self, roots: Iterable[tuple[str, Path]]) -> None:
        self._roots = list(roots)
        self._index: dict[str, dict] = {}
        self._cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
        self._lock = threading.Lock()
        self.scan()

    @property
    def roots(self) -> list[tuple[str, Path]]:
        return self._roots

    def scan(self) -> list[dict]:
        index: dict[str, dict] = {}
        for label, root in self._roots:
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*")):
                if path.suffix.lower() not in FONT_EXTENSIONS or not path.is_file():
                    continue
                rel = path.relative_to(root).as_posix()
                try:
                    family, style = ImageFont.truetype(str(path), 10).getname()
                except Exception:  # noqa: BLE001 - unreadable / unsupported font file
                    _LOGGER.debug("Skipping unreadable font %s", path)
                    continue
                font_id = f"{label}:{rel}"
                index[font_id] = {
                    "id": font_id,
                    "family": family,
                    "style": style,
                    "source": "google" if rel.startswith(GOOGLE_SUBDIR + "/") else label,
                    "file": rel,
                    "path": str(path),
                }
        with self._lock:
            self._index = index
            self._cache.clear()
        return self.list()

    def list(self) -> list[dict]:
        with self._lock:
            items = [{k: v for k, v in f.items() if k != "path"} for f in self._index.values()]
        return sorted(items, key=lambda f: (f["family"].lower(), f["style"].lower()))

    def load(self, font_id: str, size: int):
        """Return a PIL font; unknown ids fall back to Pillow's bundled vector font."""
        key = (font_id, size)
        with self._lock:
            cached = self._cache.get(key)
            entry = self._index.get(font_id)
        if cached is not None:
            return cached
        font = None
        if entry is not None:
            try:
                font = ImageFont.truetype(entry["path"], size)
            except Exception:  # noqa: BLE001
                _LOGGER.warning("Cannot load font %s", font_id)
        if font is None:
            try:
                font = ImageFont.load_default(size)
            except TypeError:  # Pillow < 10.1
                font = ImageFont.load_default()
        with self._lock:
            self._cache[key] = font
        return font


def google_css_url(family: str, weight: int, italic: bool) -> str:
    fam = quote_plus(family)
    spec = f"ital,wght@1,{weight}" if italic else f"wght@{weight}"
    return f"https://fonts.googleapis.com/css2?family={fam}:{spec}"


def parse_google_css(css: str) -> str:
    """Return the first TrueType URL on fonts.gstatic.com found in a css2 response."""
    for m in re.finditer(r"url\((https://[^)]+)\)\s*format\('(truetype|opentype)'\)", css):
        url = m.group(1)
        if urlparse(url).hostname == "fonts.gstatic.com":
            return url
    raise ValueError("no TrueType file offered by Google Fonts for this family/weight")


def google_font_filename(family: str, weight: int, italic: bool) -> str:
    return f"{re.sub(r'[^A-Za-z0-9]+', '', family)}-{weight}{'-italic' if italic else ''}.ttf"


async def download_google_font(session, dest_dir: Path, family: str, weight: int, italic: bool) -> Path:
    """Download one Google Fonts style into ``dest_dir/google``. Raises ValueError on bad input/response."""
    family = family.strip()
    if not _FAMILY_RE.match(family):
        raise ValueError("invalid font family name")
    if weight not in range(100, 1000, 100):
        raise ValueError("weight must be 100..900")
    async with session.get(
        google_css_url(family, weight, italic), headers={"User-Agent": _CSS_UA}
    ) as resp:
        if resp.status != 200:
            raise ValueError(f"Google Fonts answered HTTP {resp.status} (family/weight not available?)")
        css = await resp.text()
    url = parse_google_css(css)
    async with session.get(url) as resp:
        if resp.status != 200:
            raise ValueError(f"font download failed (HTTP {resp.status})")
        # StreamReader.read(n) may return a partial body: read chunks until EOF, with a hard cap.
        data = bytearray()
        async for chunk in resp.content.iter_chunked(64 * 1024):
            data.extend(chunk)
            if len(data) > MAX_FONT_BYTES:
                raise ValueError("font file too large")
    data = bytes(data)
    target = dest_dir / GOOGLE_SUBDIR / google_font_filename(family, weight, italic)
    # file I/O + font parsing must not run on the event loop
    await asyncio.get_running_loop().run_in_executor(None, _store_font, target, data)
    return target


def _store_font(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    try:
        ImageFont.truetype(str(target), 10)
    except Exception as err:  # noqa: BLE001
        target.unlink(missing_ok=True)
        raise ValueError("downloaded file is not a usable font") from err
