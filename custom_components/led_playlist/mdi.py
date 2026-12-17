"""Material Design Icons from Home Assistant's own frontend package (no download, no extra dependency).

HA ships them as ``hass_frontend/static/mdi``: ``iconMetadata.json`` (a list of alphabetical chunks),
one ``<hash>.json`` per chunk (``{"icon-name": "SVG path", ...}``) and ``iconList.json`` (names + search
keywords). That layout belongs to the frontend, so everything here fails soft: if it is missing or
changed, icons are simply unavailable.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path

_LOGGER = logging.getLogger(__name__)
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")


def normalize_name(value: object) -> str | None:
    """"mdi:weather-sunny", " Weather-Sunny " -> "weather-sunny"; None if it cannot be an icon name."""
    if not isinstance(value, str):
        return None
    name = value.strip().lower()
    if name.startswith("mdi:"):
        name = name[4:]
    return name if _NAME.match(name) else None


class MdiIcons:
    def __init__(self, root: Path | None) -> None:
        self.root = root
        self._lock = threading.Lock()
        self._parts: list[tuple[str, str]] | None = None  # (first icon name, file), ascending
        self._loaded: dict[str, dict[str, str]] = {}
        self._catalog: list[dict] | None = None
        self._everything: dict[str, str] | None = None

    # ---------------------------------------------------------------- loading
    def _read(self, name: str) -> object | None:
        if self.root is None:
            return None
        try:
            return json.loads((self.root / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _index(self) -> list[tuple[str, str]]:
        if self._parts is None:
            meta = self._read("iconMetadata.json")
            parts: list[tuple[str, str]] = []
            if isinstance(meta, dict) and isinstance(meta.get("parts"), list):
                for p in meta["parts"]:
                    if isinstance(p, dict) and isinstance(p.get("file"), str) and re.fullmatch(r"[0-9a-zA-Z_-]+", p["file"]):
                        parts.append((str(p.get("start") or ""), p["file"]))
            parts.sort()
            self._parts = parts
        return self._parts

    def _chunk(self, file: str) -> dict[str, str]:
        if file not in self._loaded:
            data = self._read(file + ".json")
            self._loaded[file] = (
                {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}
                if isinstance(data, dict)
                else {}
            )
        return self._loaded[file]

    @property
    def available(self) -> bool:
        with self._lock:
            return bool(self._index())

    def path(self, value: object) -> str | None:
        """SVG path data (24x24 box) for an icon name, or None."""
        name = normalize_name(value)
        if name is None:
            return None
        with self._lock:
            parts = self._index()
            if not parts:
                return None
            chosen = parts[0][1]
            for start, file in parts:  # chunks are alphabetical: the last one starting at or before the name
                if start <= name:
                    chosen = file
                else:
                    break
            hit = self._chunk(chosen).get(name)
            if hit is None:  # chunk boundaries are the frontend's business: fall back to a full scan once
                if self._everything is None:
                    self._everything = {}
                    for _start, file in parts:
                        self._everything.update(self._chunk(file))
                hit = self._everything.get(name)
            return hit

    # ---------------------------------------------------------------- search
    def _names(self) -> list[dict]:
        if self._catalog is None:
            data = self._read("iconList.json")
            self._catalog = [
                {"name": i["name"], "keywords": [k for k in i.get("keywords", []) if isinstance(k, str)]}
                for i in (data if isinstance(data, list) else [])
                if isinstance(i, dict) and isinstance(i.get("name"), str)
            ]
        return self._catalog

    def search(self, query: str, limit: int = 40) -> list[dict[str, str]]:
        """Icons whose name or keywords contain every word of ``query``: [{"name", "path"}]."""
        tokens = [t for t in re.split(r"[\s:_]+", (query or "").lower().replace("mdi:", "")) if t][:6]
        if not tokens:
            return []
        scored: list[tuple[int, str]] = []
        with self._lock:
            catalog = self._names()
        joined = " ".join(tokens)
        for item in catalog:
            name = item["name"]
            hay = name + " " + " ".join(item["keywords"])
            if not all(t in hay for t in tokens):
                continue
            if name == joined.replace(" ", "-"):
                rank = 0
            elif name.startswith(tokens[0]):
                rank = 1
            elif all(t in name for t in tokens):
                rank = 2
            else:
                rank = 3
            scored.append((rank * 1000 + len(name), name))
        scored.sort()
        out = []
        for _rank, name in scored[: max(1, min(limit, 100))]:
            path = self.path(name)
            if path:
                out.append({"name": name, "path": path})
        return out

    def count(self) -> int:
        with self._lock:
            return len(self._names())


def frontend_mdi_dir() -> Path | None:
    """HA's own copy of the icons, or None when the frontend package has another layout."""
    try:
        import hass_frontend

        root = Path(hass_frontend.where()) / "static" / "mdi"
    except Exception:  # noqa: BLE001 - not installed / changed
        return None
    return root if (root / "iconMetadata.json").is_file() else None
