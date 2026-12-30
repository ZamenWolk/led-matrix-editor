"""One LedDisplay per config entry: stores the playlist, renders it, pushes it over MQTT.

Templates are evaluated when you publish and the result is frozen on the display. Nothing is ever
re-rendered or re-sent behind your back: the only automatic send is replaying the frames exactly as
last published when the display reports it runs a different version (e.g. after a flash wipe).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from homeassistant.components import mqtt, persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import TemplateError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.template import Template

from . import animation, encoding, model, renderer
from .const import (
    CONF_EXTRA_FONT_DIR,
    CONF_FRAME_DELAY,
    CONF_FRAME_TOPIC,
    CONF_HEIGHT,
    CONF_QOS,
    CONF_RESEND,
    CONF_STATUS_TOPIC,
    CONF_WIDTH,
    DEFAULT_FRAME_DELAY,
    DEFAULT_FRAME_TOPIC,
    DEFAULT_QOS,
    FONTS_SUBDIR,
    IMAGES_SUBDIR,
)
from .fonts import FontRegistry, download_google_font
from .images import WEATHER_ROLES, ImageStore
from .mdi import MdiIcons, frontend_mdi_dir

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
_HEX_VERSION = re.compile(r"^(0x)?[0-9A-Fa-f]{1,8}$")
STATUS_IGNORE_AFTER_PUBLISH = 30  # s: the ESP may still report its old version while we stream
RESEND_COOLDOWN = 120  # s between resends of the same playlist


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


class LedDisplay:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.store: Store = Store(hass, STORE_VERSION, f"led_playlist.{entry.entry_id}")
        self.published_store: Store = Store(hass, STORE_VERSION, f"led_playlist.{entry.entry_id}.published")
        self.library: dict = {"version": 2, "playlists": []}
        self.published: Published | None = None
        self.device_version: int | None = None
        self.fonts: FontRegistry | None = None
        self.images: ImageStore | None = None
        self.mdi: MdiIcons | None = None
        self._lock = asyncio.Lock()
        self._unsub: list[CALLBACK_TYPE] = []
        self._listeners: list[CALLBACK_TYPE] = []
        self._last_resend = 0.0
        self._sent_at = 0.0

    # ------------------------------------------------------------- config
    @property
    def conf(self) -> dict[str, Any]:
        return {**self.entry.data, **self.entry.options}

    @property
    def width(self) -> int:
        return int(self.conf.get(CONF_WIDTH, 128))

    @property
    def height(self) -> int:
        return int(self.conf.get(CONF_HEIGHT, 64))

    @property
    def size(self) -> tuple[int, int]:
        return (self.width, self.height)

    @property
    def fonts_dir(self) -> Path:
        return Path(self.hass.config.path(FONTS_SUBDIR))

    @property
    def images_dir(self) -> Path:
        return Path(self.hass.config.path(IMAGES_SUBDIR))

    def _font_roots(self) -> list[tuple[str, Path]]:
        roots = [("fonts", self.fonts_dir)]
        extra = (self.conf.get(CONF_EXTRA_FONT_DIR) or "").strip()
        if extra:
            if self.hass.config.is_allowed_path(extra):
                roots.append(("extra", Path(extra)))
            else:
                _LOGGER.warning(
                    "Extra font dir %s is not in allowlist_external_dirs, ignoring it", extra
                )
        return roots

    # ------------------------------------------------------------ lifecycle
    async def async_start(self) -> None:
        def _init_dirs() -> tuple[FontRegistry, ImageStore, MdiIcons]:
            self.fonts_dir.mkdir(parents=True, exist_ok=True)
            self.images_dir.mkdir(parents=True, exist_ok=True)
            return FontRegistry(self._font_roots()), ImageStore(self.images_dir), MdiIcons(frontend_mdi_dir())

        self.fonts, self.images, self.mdi = await self.hass.async_add_executor_job(_init_dirs)
        self.library = model.normalize_library(await self.store.async_load(), self.width, self.height)

        pub = Published.from_store(await self.published_store.async_load())
        if pub and (pub.width, pub.height) == self.size:
            self.published = pub
            if pub.playlist_id is None and len(self.library["playlists"]) == 1:
                # published before playlists existed: it came from the one that was migrated to "Default"
                only = self.library["playlists"][0]
                pub.playlist_id, pub.playlist_name = only["id"], only["name"]

        topic = (self.conf.get(CONF_STATUS_TOPIC) or "").strip()
        if topic:
            self._unsub.append(await mqtt.async_subscribe(self.hass, topic, self._status_msg, 0))

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsub:
            unsub()
        self._unsub.clear()
        self._listeners.clear()

    # ------------------------------------------------------------ listeners
    @callback
    def async_add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call ``listener`` when the playlists, the playlist on the display or the sync state change."""
        self._listeners.append(listener)

        @callback
        def _remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _remove

    @callback
    def _changed(self) -> None:
        for listener in list(self._listeners):
            listener()

    # ------------------------------------------------------------- storage
    @property
    def active(self) -> dict | None:
        """The saved playlist that is on the display (last published), if it still exists."""
        if self.published and self.published.playlist_id:
            return model.find_playlist(self.library, self.published.playlist_id)
        return None

    def find(self, ref: Any = None) -> dict:
        """A playlist by id or name; no ref means the active one, else the first. Raises LookupError."""
        if ref in (None, ""):
            return self.active or self.library["playlists"][0]
        found = model.find_playlist(self.library, ref)
        if found is None:
            raise LookupError(f"No playlist {ref!r} on display {self.entry.title}")
        return found

    @property
    def playlist(self) -> dict:
        """The frames of the default (active, else first) playlist."""
        return self.find()["playlist"]

    def summaries(self) -> list[dict[str, Any]]:
        active = self.active
        return [
            {
                "id": p["id"],
                "name": p["name"],
                "frames": len(p["playlist"]["frames"]),
                "active": active is not None and p["id"] == active["id"],
            }
            for p in self.library["playlists"]
        ]

    async def _save_library(self) -> None:
        await self.store.async_save(self.library)
        self._changed()

    async def async_set_playlist(self, raw: dict, ref: Any = None) -> dict:
        entry = self.find(ref)
        entry["playlist"] = model.normalize_playlist(raw, self.width, self.height)
        await self._save_library()
        return entry["playlist"]

    async def async_create_playlist(self, name: str, copy_from: Any = None) -> dict:
        if len(self.library["playlists"]) >= model.MAX_PLAYLISTS:
            raise ValueError(f"at most {model.MAX_PLAYLISTS} playlists per display")
        source = self.find(copy_from)["playlist"] if copy_from else None
        base = model.clean_playlist_name(name, "Playlist")
        names = [p["name"] for p in self.library["playlists"]]
        if source is None:
            playlist = model.default_playlist(self.width, self.height)
        else:  # ids only have to be unique within one playlist, so a plain copy is fine
            playlist = model.normalize_playlist(source, self.width, self.height)
        entry = {"id": model.new_id(), "name": model.unique_name(base, names), "playlist": playlist}
        self.library["playlists"].append(entry)
        await self._save_library()
        return entry

    async def async_rename_playlist(self, ref: Any, name: str) -> dict:
        entry = self.find(ref)
        others = [p["name"] for p in self.library["playlists"] if p is not entry]
        entry["name"] = model.unique_name(model.clean_playlist_name(name, entry["name"]), others)
        if self.published and self.published.playlist_id == entry["id"]:
            self.published.playlist_name = entry["name"]
            await self.published_store.async_save(self.published.to_store())
        await self._save_library()
        return entry

    async def async_delete_playlist(self, ref: Any) -> None:
        """Delete a saved playlist. If it is the one on the display, the display keeps showing it
        (the published frames are independent) until another playlist is published."""
        if len(self.library["playlists"]) <= 1:
            raise ValueError("a display needs at least one playlist")
        entry = self.find(ref)
        self.library["playlists"].remove(entry)
        await self._save_library()

    # ------------------------------------------------------------- templates
    def render_text(
        self, text: str, fallback: str = model.DEFAULT_FALLBACK, check_bad: bool = True
    ) -> tuple[str, str | None]:
        """Evaluate a text template. Returns (text to draw, warning or None).

        A failing template, or a result containing "unavailable" / "unknown", is replaced by the
        layer's fallback: these frames are frozen on the display, a stale "unavailable" would stay.
        """
        if not model.has_template(text):
            return text, None
        try:
            out = Template(text, self.hass).async_render(parse_result=False)
        except TemplateError as err:
            return fallback, f"template failed ({err}), used {fallback!r}"
        out = "" if out is None else str(out)
        if check_bad and model.is_bad_value(out):
            return fallback, f"template gave {out!r}, used {fallback!r}"
        return out, None

    def resolve_texts(self, frame: dict) -> tuple[dict[str, str], dict[str, str]]:
        """Run in the event loop (template engine). Returns (layer id -> text, layer id -> error)."""
        texts: dict[str, str] = {}
        errors: dict[str, str] = {}
        for layer in frame["layers"]:
            if not layer["visible"]:
                continue
            if layer["type"] == "text":
                out, err = self.render_text(layer["text"], layer["fallback"])
            elif layer["type"] == "icon":
                out, err = self.render_text(layer["icon"], layer["fallback"], check_bad=False)
            elif layer["type"] == "image":
                # a path may legitimately contain "unknown" (unknown.png): a missing file is handled by
                # the renderer, only a failing template needs the fallback here
                out, err = self.render_text(layer["path"], layer["fallback"], check_bad=False)
            else:
                continue
            texts[layer["id"]] = out
            if err:
                errors[layer["id"]] = err
        return texts, errors

    # --------------------------------------------------------------- render
    async def async_render_frame(self, frame: dict) -> dict[str, Any]:
        """Device-accurate preview of one (possibly unsaved) frame, with templates as of now."""
        frame = model.normalize_frame(frame, self.width, self.height)
        texts, errors = self.resolve_texts(frame)
        result = await self.hass.async_add_executor_job(
            renderer.render_for_preview, frame, texts, self.fonts, self.size, self.images, self.mdi
        )
        resolved = {k: texts[k] for k in texts if model.has_template(_layer_text(frame, k))}
        resolved.update(result["used"])  # image layers: the file finally drawn (after the fallback)
        return {
            "png": result["png"],
            "boxes": result["boxes"],
            "errors": {**errors, **result["image_warnings"]},
            "resolved": resolved,
        }

    async def async_render_playlist(self, ref: Any = None) -> list[dict[str, Any]]:
        """A saved playlist with templates as of now (draft; may differ from what is on the display)."""
        playlist = self.find(ref)["playlist"]
        flags = model.frame_flags(playlist)
        frames = []
        for frame, word in zip(playlist["frames"], flags, strict=True):
            frames.append(
                {"id": frame["id"], "duration_ms": frame["duration_ms"], "flags": word,
                 **await self.async_render_frame(frame)}
            )
        return frames

    async def async_published_preview(self) -> list[dict[str, Any]]:
        """The frames as last sent to the display, decoded from the stored messages."""
        pub = self.published
        if pub is None:
            return []

        def _decode() -> list[dict[str, Any]]:
            out = []
            for index, (enc, payload, ms) in enumerate(pub.frames):
                raw = payload if enc == encoding.ENC_RAW else encoding.rle_decode(payload, pub.width * pub.height)
                img = renderer.device_view(raw, (pub.width, pub.height))
                out.append({"id": str(index), "duration_ms": ms, "flags": pub.flags_of(index),
                            "png": renderer.png_data_uri(img), "errors": {}})
            return out

        return await self.hass.async_add_executor_job(_decode)

    def _build(
        self, frames: list[dict], texts: list[dict[str, str]], salt: int, flags: list[int] | None = None
    ) -> tuple[int, list[tuple[int, bytes, int]], list[str]]:
        """Executor: render + encode. Returns (version, [(encoding, payload, duration)], image warnings)."""
        raws: list[tuple[bytes, int]] = []
        encoded: list[tuple[int, bytes, int]] = []
        problems: list[str] = []
        for n, (frame, frame_texts) in enumerate(zip(frames, texts, strict=True), 1):
            image_warnings: dict[str, str] = {}
            img, _ = renderer.render_frame(
                frame, frame_texts, self.fonts, self.size, self.images, image_warnings, None, self.mdi
            )
            for layer_id, msg in image_warnings.items():
                name = next(l["name"] for l in frame["layers"] if l["id"] == layer_id)
                problems.append(f"Frame {n} ({frame['name']}), layer {name!r}: {msg}")
            raw, enc, payload = renderer.encode_frame_for_device(img)
            raws.append((raw, frame["duration_ms"]))
            encoded.append((enc, payload, frame["duration_ms"]))
        version = encoding.compute_version(raws, self.width, self.height, salt, flags)
        return version, encoded, problems

    # -------------------------------------------------------------- publish
    async def _send(self, pub: Published) -> None:
        topic = (self.conf.get(CONF_FRAME_TOPIC) or DEFAULT_FRAME_TOPIC).strip()
        qos = int(self.conf.get(CONF_QOS, DEFAULT_QOS))
        delay = int(self.conf.get(CONF_FRAME_DELAY, DEFAULT_FRAME_DELAY)) / 1000
        count = len(pub.frames)
        self._sent_at = time.monotonic()
        for index, (enc, payload, duration) in enumerate(pub.frames):
            message = encoding.build_message(
                encoding=enc, payload=payload, version=pub.version, index=index, count=count,
                duration_ms=duration, width=pub.width, height=pub.height, flags=pub.flags_of(index),
            )
            # retain=False on purpose: all frames share one topic, a retained message would only
            # ever hold the last frame. The ESP persists the playlist in flash instead.
            await mqtt.async_publish(self.hass, topic, message, qos, False)
            if delay and index < count - 1:
                await asyncio.sleep(delay)
        self._sent_at = time.monotonic()

    def _info(self, pub: Published, *, skipped: bool, reason: str) -> PublishInfo:
        return PublishInfo(
            version=pub.version, when=pub.when, frames=len(pub.frames), bytes=pub.size_bytes,
            encodings=[e for e, _, _ in pub.frames], skipped=skipped, reason=reason,
            playlist_id=pub.playlist_id, playlist_name=pub.playlist_name,
        )

    async def async_publish(
        self, *, force: bool = False, reason: str = "manual", playlist: Any = None
    ) -> PublishInfo:
        """Evaluate the templates now, render, and stream a playlist to the display.

        playlist: id or name of the saved playlist; default is the one already on the display (else the first).

        The result is frozen: it stays on the display until you publish again.
        force: use a fresh version id even if the pixels are unchanged (the display ignores an
               identical version, so without it an unchanged publish is skipped).
        """
        async with self._lock:
            if not await mqtt.async_wait_for_mqtt_client(self.hass):
                raise RuntimeError("MQTT is not available")

            entry = self.find(playlist)
            frames = entry["playlist"]["frames"]
            texts: list[dict[str, str]] = []
            warnings: list[str] = []
            for n, frame in enumerate(frames, 1):
                frame_texts, errors = self.resolve_texts(frame)
                for layer_id, err in errors.items():
                    name = next(l["name"] for l in frame["layers"] if l["id"] == layer_id)
                    warnings.append(f"Frame {n} ({frame['name']}), layer {name!r}: {err}")
                texts.append(frame_texts)
            for w in warnings:
                _LOGGER.warning("%s", w)

            salt = random.getrandbits(32) if force else 0
            flags = model.frame_flags(entry["playlist"])
            version, encoded, image_problems = await self.hass.async_add_executor_job(
                self._build, frames, texts, salt, flags
            )
            for w in image_problems:
                _LOGGER.warning("%s", w)
            warnings.extend(image_problems)

            if self.published and version == self.published.version and not force:
                if self.published.playlist_id != entry["id"]:  # same pixels, different playlist: remember which
                    self.published.playlist_id, self.published.playlist_name = entry["id"], entry["name"]
                    await self.published_store.async_save(self.published.to_store())
                    self._changed()
                info = self._info(self.published, skipped=True, reason=reason)
                info.warnings = warnings
                self._notify(reason, warnings)
                return info

            pub = Published(
                version, time.time(), self.width, self.height, encoded,
                playlist_id=entry["id"], playlist_name=entry["name"],
                flags=flags if any(flags) else [],
            )
            await self._send(pub)
            self.published = pub
            await self.published_store.async_save(pub.to_store())
            self._changed()
            _LOGGER.info(
                "Published playlist %r %08X: %d frames, %d bytes (%s)",
                entry["name"], version, len(encoded), pub.size_bytes, reason,
            )
            info = self._info(pub, skipped=False, reason=reason)
            info.warnings = warnings
            self._notify(reason, warnings)
            return info

    @callback
    def _notify(self, reason: str, warnings: list[str]) -> None:
        """Headless publishes (automations) have no UI to show warnings: use a persistent notification."""
        if reason != "service":
            return
        nid = f"led_playlist_{self.entry.entry_id}"
        if warnings:
            persistent_notification.async_create(
                self.hass,
                "\n".join(f"- {w}" for w in warnings),
                title=f"LED Playlist {self.entry.title}: published with warnings",
                notification_id=nid,
            )
        else:
            persistent_notification.async_dismiss(self.hass, nid)

    async def async_resend(self, reason: str = "resend") -> bool:
        """Replay the frames exactly as last published (no re-render, templates stay frozen)."""
        async with self._lock:
            if self.published is None:
                _LOGGER.warning("Nothing published yet, cannot resend: publish from the editor first")
                return False
            if not await mqtt.async_wait_for_mqtt_client(self.hass):
                return False
            await self._send(self.published)
            _LOGGER.info("Resent playlist %08X (%s)", self.published.version, reason)
            return True

    # ---------------------------------------------------------------- status
    @callback
    def _status_msg(self, msg: Any) -> None:
        payload = msg.payload if isinstance(msg.payload, str) else bytes(msg.payload).decode(errors="ignore")
        version = parse_device_version(payload)
        if version is None:
            return
        self.device_version = version
        self._changed()
        now = time.monotonic()
        if (
            self.published
            and version != self.published.version
            and self.conf.get(CONF_RESEND, True)
            and now - self._sent_at > STATUS_IGNORE_AFTER_PUBLISH
            and now - self._last_resend > RESEND_COOLDOWN
        ):
            self._last_resend = now
            _LOGGER.info(
                "Display reports playlist %08X, expected %08X: resending", version, self.published.version
            )
            self.entry.async_create_background_task(
                self.hass, self.async_resend("device-out-of-sync"), "led_playlist_resend"
            )

    def status(self) -> dict[str, Any]:
        pub = self.published
        return {
            "version": f"{pub.version:08X}" if pub else None,
            "published_at": pub.when if pub else None,
            "frames": len(pub.frames) if pub else 0,
            "bytes": pub.size_bytes if pub else 0,
            "encodings": [e for e, _, _ in pub.frames] if pub else [],
            "device_version": f"{self.device_version:08X}" if self.device_version is not None else None,
            "in_sync": (
                self.device_version == pub.version if self.device_version is not None and pub else None
            ),
            "playlist_id": pub.playlist_id if pub else None,
            "playlist_name": pub.playlist_name if pub else None,
            "frame_topic": self.conf.get(CONF_FRAME_TOPIC) or DEFAULT_FRAME_TOPIC,
            "status_topic": self.conf.get(CONF_STATUS_TOPIC) or None,
        }

    # ----------------------------------------------------------------- icons
    async def async_icons_available(self) -> bool:
        return await self.hass.async_add_executor_job(lambda: self.mdi.available)

    async def async_icon_search(self, query: str) -> list[dict[str, str]]:
        return await self.hass.async_add_executor_job(self.mdi.search, query)

    # ---------------------------------------------------------------- images
    async def async_list_images(self, rescan: bool = False) -> list[dict]:
        return await self.hass.async_add_executor_job(self.images.list)

    async def async_image_palette(self, path: str) -> list[str]:
        return await self.hass.async_add_executor_job(self.images.palette, path)

    async def async_import_animation(self, path: str, options: dict) -> dict:
        """Frames made from an animated image of the images folder (nothing is stored)."""

        def convert() -> dict:
            file = self.images.resolve(path)
            if file is None:
                raise ValueError(f"image {path!r} not found")
            return animation.convert(file, (self.width, self.height), options)

        return await self.hass.async_add_executor_job(convert)

    async def async_upload_image(self, name: str, data: bytes) -> list[dict]:
        await self.hass.async_add_executor_job(self.images.save_upload, name, data)
        return await self.async_list_images()

    async def async_install_weather_icons(self) -> tuple[int, int, list[dict]]:
        source = Path(__file__).parent / "icons" / "weather"
        added, updated = await self.hass.async_add_executor_job(self.images.install_folder, source, "weather")
        return added, updated, await self.async_list_images()

    @staticmethod
    def weather_roles() -> dict[str, str]:
        return dict(WEATHER_ROLES)

    # ----------------------------------------------------------------- fonts
    async def async_list_fonts(self, rescan: bool = False) -> list[dict]:
        if rescan:
            return await self.hass.async_add_executor_job(self.fonts.scan)
        return self.fonts.list()

    async def async_add_google_font(self, family: str, weight: int, italic: bool) -> list[dict]:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        await download_google_font(
            async_get_clientsession(self.hass), self.fonts_dir, family, weight, italic
        )
        return await self.hass.async_add_executor_job(self.fonts.scan)


def _layer_text(frame: dict, layer_id: str) -> str:
    return next(
        (
            layer.get("text") or layer.get("path") or layer.get("icon") or ""
            for layer in frame["layers"]
            if layer["id"] == layer_id
        ),
        "",
    )
