"""One LedDisplay per config entry: stores the playlist, renders it, pushes it over MQTT.

Templates are evaluated when you publish and the result is frozen on the display. Nothing is ever
re-rendered or re-sent behind your back: the only automatic send is replaying the frames exactly as
last published when the display reports it runs a different version (e.g. after a flash wipe).
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from pathlib import Path
from typing import Any

from homeassistant.components import mqtt, persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import TemplateError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.template import Template

from . import encoding, model, renderer, timeline
from .assets import DisplayAssets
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
from .fonts import FontRegistry
from .images import ImageStore
from .mdi import MdiIcons, frontend_mdi_dir
from .playlists import PlaylistLibrary
from .published import Published, PublishInfo, parse_device_version

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
STATUS_IGNORE_AFTER_PUBLISH = 30  # s: the ESP may still report its old version while we stream
RESEND_COOLDOWN = 120  # s between resends of the same playlist


class LedDisplay(PlaylistLibrary, DisplayAssets):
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

    def assets(self) -> timeline.Assets:
        return timeline.Assets(self.size, self.fonts, self.images, self.mdi)

    async def async_animate_frame(self, frame: dict, can_repeat: bool, pictures: bool) -> dict[str, Any]:
        """The pictures one (possibly unsaved) frame is played as, with templates as of now."""
        frame = model.normalize_frame(frame, self.width, self.height)
        texts, errors = self.resolve_texts(frame)
        result = await self.hass.async_add_executor_job(
            timeline.preview, frame, texts, self.assets(), can_repeat, pictures
        )
        return {**result, "errors": {**errors, **result["errors"]}}

    async def async_render_playlist(self, ref: Any = None) -> list[dict[str, Any]]:
        """A saved playlist with templates as of now (draft; may differ from what is on the display)."""
        playlist = self.find(ref)["playlist"]
        frames = playlist["frames"]
        resolved = [self.resolve_texts(frame) for frame in frames]

        def _render() -> list[dict[str, Any]]:
            show = timeline.build(frames, [t for t, _ in resolved], model.frame_flags(playlist), self.assets())
            return [
                {
                    "id": frames[source]["id"],
                    "duration_ms": ms,
                    "flags": flags,
                    "png": renderer.png_data_uri(renderer.device_view(raw, self.size)),
                    "errors": resolved[source][1],
                }
                for (raw, ms), flags, source in zip(show.shots, show.flags, show.source, strict=True)
            ]

        return await self.hass.async_add_executor_job(_render)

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
        self, frames: list[dict], texts: list[dict[str, str]], salt: int, words: list[int]
    ) -> tuple[int, timeline.Show]:
        """Executor: render + encode. Returns (version, what the display gets)."""
        show = timeline.build(frames, texts, words, self.assets())
        return encoding.compute_version(show.shots, self.width, self.height, salt, show.flags), show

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
            version, show = await self.hass.async_add_executor_job(
                self._build, frames, texts, salt, model.frame_flags(entry["playlist"])
            )
            encoded, flags = show.encoded, show.flags
            for w in show.problems:
                _LOGGER.warning("%s", w)
            warnings.extend(show.problems)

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


def _layer_text(frame: dict, layer_id: str) -> str:
    return next(
        (
            layer.get("text") or layer.get("path") or layer.get("icon") or ""
            for layer in frame["layers"]
            if layer["id"] == layer_id
        ),
        "",
    )
