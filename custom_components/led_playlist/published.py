"""What was last sent to the display, the report of a publish, and the version the display reports back."""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from typing import Any

from . import encoding

_HEX_VERSION = re.compile(r"^(0x)?[0-9A-Fa-f]{1,8}$")


@dataclass
class Published:
    """The frames exactly as last sent to the display (templates already frozen into the pixels)."""

    version: int
    when: float
    width: int
    height: int
    frames: list[tuple[int, bytes, int]] = field(default_factory=list)  # (encoding, payload, duration_ms)
    playlist_id: str | None = None  # which saved playlist this came from (None: stored before playlists existed)
    playlist_name: str | None = None
    flags: list[int] = field(default_factory=list)  # repeat groups, one word per frame (empty: none)

    def flags_of(self, index: int) -> int:
        return self.flags[index] if index < len(self.flags) else 0

    @property
    def size_bytes(self) -> int:
        return sum(encoding.HEADER_BYTES + len(p) for _, p, _ in self.frames)

    def to_store(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "when": self.when,
            "width": self.width,
            "height": self.height,
            "playlist_id": self.playlist_id,
            "playlist_name": self.playlist_name,
            "frames": [
                {"enc": e, "ms": ms, "payload": base64.b64encode(p).decode(), **({"flags": self.flags_of(i)} if self.flags_of(i) else {})}
                for i, (e, p, ms) in enumerate(self.frames)
            ],
        }

    @classmethod
    def from_store(cls, data: Any) -> Published | None:
        try:
            return cls(
                version=int(data["version"]),
                when=float(data["when"]),
                width=int(data["width"]),
                height=int(data["height"]),
                frames=[
                    (int(f["enc"]), base64.b64decode(f["payload"]), int(f["ms"])) for f in data["frames"]
                ],
                playlist_id=data.get("playlist_id") if isinstance(data.get("playlist_id"), str) else None,
                playlist_name=data.get("playlist_name") if isinstance(data.get("playlist_name"), str) else None,
                flags=[int(f.get("flags", 0)) for f in data["frames"]],
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass
class PublishInfo:
    version: int | None = None
    when: float | None = None
    frames: int = 0
    bytes: int = 0
    encodings: list[int] = field(default_factory=list)
    skipped: bool = False
    reason: str = ""
    warnings: list[str] = field(default_factory=list)
    playlist_id: str | None = None
    playlist_name: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": f"{self.version:08X}" if self.version else None,
            "published_at": self.when,
            "frames": self.frames,
            "bytes": self.bytes,
            "encodings": self.encodings,
            "skipped": self.skipped,
            "reason": self.reason,
            "warnings": self.warnings,
            "playlist_id": self.playlist_id,
            "playlist_name": self.playlist_name,
        }


def parse_device_version(payload: str) -> int | None:
    """The ESP reports the playlist version it runs: 8 hex digits (00000000 = nothing loaded)."""
    text = payload.strip()
    if text.startswith("{"):
        try:
            value = json.loads(text).get("version")
        except (ValueError, AttributeError):
            return None
        if isinstance(value, int):
            return value
        text = str(value or "").strip()
    if _HEX_VERSION.match(text):
        return int(text, 16)
    return None
