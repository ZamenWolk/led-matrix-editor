"""Websocket API used by the editor panel (admin) and the Lovelace card (read-only preview)."""

from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .manager import LedDisplay

_LOGGER = logging.getLogger(__name__)


def _display(hass: HomeAssistant, connection, msg: dict) -> LedDisplay | None:
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN or entry.state.value != "loaded":
        connection.send_error(msg["id"], "not_found", "Unknown or not loaded LED Playlist display")
        return None
    return entry.runtime_data


def _entry_for(display: LedDisplay, connection, msg: dict, ref) -> dict | None:
    """The playlist entry for an id/name (None = active, else first); sends an error if it does not exist."""
    try:
        return display.find(ref)
    except LookupError as err:
        connection.send_error(msg["id"], "not_found", str(err))
        return None


def _library_result(display: LedDisplay, entry: dict) -> dict:
    return {
        "playlists": display.summaries(),
        "playlist_id": entry["id"],
        "playlist_name": entry["name"],
        "playlist": entry["playlist"],
        "status": display.status(),
    }


def async_register_websocket(hass: HomeAssistant) -> None:
    for handler in (
        ws_list,
        ws_get,
        ws_save,
        ws_playlist_create,
        ws_playlist_rename,
        ws_playlist_delete,
        ws_render_frame,
        ws_animate_frame,
        ws_preview,
        ws_publish,
        ws_fonts,
        ws_font_google,
        ws_images,
        ws_image_palette,
        ws_import_animation,
        ws_install_weather_icons,
        ws_icon_search,
    ):
        websocket_api.async_register_command(hass, handler)


@websocket_api.websocket_command({vol.Required("type"): "led_playlist/list"})
@callback
def ws_list(hass: HomeAssistant, connection, msg: dict) -> None:
    connection.send_result(
        msg["id"],
        [
            {
                "entry_id": e.entry_id,
                "title": e.title,
                "width": e.runtime_data.width,
                "height": e.runtime_data.height,
            }
            for e in hass.config_entries.async_loaded_entries(DOMAIN)
        ],
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "led_playlist/get",
        vol.Required("entry_id"): str,
        vol.Optional("playlist_id"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_get(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    if (entry := _entry_for(display, connection, msg, msg.get("playlist_id"))) is None:
        return
    connection.send_result(
        msg["id"],
        {
            "title": display.entry.title,
            "width": display.width,
            "height": display.height,
            **_library_result(display, entry),
            "fonts": display.fonts.list(),
            "fonts_dir": str(display.fonts_dir),
            "images": await display.async_list_images(),
            "images_dir": str(display.images_dir),
            "weather_roles": display.weather_roles(),
            "icons_available": await display.async_icons_available(),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "led_playlist/save",
        vol.Required("entry_id"): str,
        vol.Required("playlist"): dict,
        vol.Optional("playlist_id"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    if (entry := _entry_for(display, connection, msg, msg.get("playlist_id"))) is None:
        return
    playlist = await display.async_set_playlist(msg["playlist"], entry["id"])
    connection.send_result(msg["id"], {"playlist": playlist, "playlist_id": entry["id"]})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "led_playlist/playlist_create",
        vol.Required("entry_id"): str,
        vol.Required("name"): str,
        vol.Optional("copy_from"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_playlist_create(hass: HomeAssistant, connection, msg: dict) -> None:
    """New empty playlist, or a copy of ``copy_from`` (id or name)."""
    if (display := _display(hass, connection, msg)) is None:
        return
    if msg.get("copy_from") and _entry_for(display, connection, msg, msg["copy_from"]) is None:
        return
    try:
        entry = await display.async_create_playlist(msg["name"], msg.get("copy_from"))
    except ValueError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], _library_result(display, entry))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "led_playlist/playlist_rename",
        vol.Required("entry_id"): str,
        vol.Required("playlist_id"): str,
        vol.Required("name"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_playlist_rename(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    if _entry_for(display, connection, msg, msg["playlist_id"]) is None:
        return
    entry = await display.async_rename_playlist(msg["playlist_id"], msg["name"])
    connection.send_result(msg["id"], _library_result(display, entry))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "led_playlist/playlist_delete",
        vol.Required("entry_id"): str,
        vol.Required("playlist_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_playlist_delete(hass: HomeAssistant, connection, msg: dict) -> None:
    """Delete a saved playlist. Returns the library with the new default selection."""
    if (display := _display(hass, connection, msg)) is None:
        return
    if _entry_for(display, connection, msg, msg["playlist_id"]) is None:
        return
    try:
        await display.async_delete_playlist(msg["playlist_id"])
    except ValueError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], _library_result(display, display.find()))


@websocket_api.websocket_command(
    {vol.Required("type"): "led_playlist/render_frame", vol.Required("entry_id"): str, vol.Required("frame"): dict}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_render_frame(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    connection.send_result(msg["id"], await display.async_render_frame(msg["frame"]))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "led_playlist/animate_frame",
        vol.Required("entry_id"): str,
        vol.Required("frame"): dict,
        vol.Optional("can_repeat", default=True): bool,
        vol.Optional("pictures", default=True): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_animate_frame(hass: HomeAssistant, connection, msg: dict) -> None:
    """The pictures a frame with moving or animated layers is played as."""
    if (display := _display(hass, connection, msg)) is None:
        return
    try:
        result = await display.async_animate_frame(msg["frame"], msg["can_repeat"], msg["pictures"])
    except ValueError as err:
        connection.send_error(msg["id"], "too_big", str(err))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "led_playlist/preview",
        vol.Required("entry_id"): str,
        vol.Optional("source", default="published"): vol.In(["published", "draft"]),
        vol.Optional("playlist_id"): vol.Any(str, None),
    }
)
@websocket_api.async_response
async def ws_preview(hass: HomeAssistant, connection, msg: dict) -> None:
    """Frames for the Lovelace card (read-only, so dashboards for non-admins work).

    published: exactly what was last sent to the display (templates frozen at publish time). With
               playlist_id (id or name) set, only if that playlist is the one on the display.
    draft:     a saved playlist (playlist_id, else the active one) with templates evaluated now
    """
    if (display := _display(hass, connection, msg)) is None:
        return
    ref = msg.get("playlist_id")
    entry = _entry_for(display, connection, msg, ref)
    if entry is None:
        return
    pub = display.published
    on_display = bool(pub) and (not ref or pub.playlist_id == entry["id"])
    if msg["source"] == "published":
        frames = await display.async_published_preview() if on_display else []
    else:
        try:
            frames = await display.async_render_playlist(entry["id"])
        except ValueError as err:
            connection.send_error(msg["id"], "too_big", str(err))
            return
    connection.send_result(
        msg["id"],
        {
            "width": display.width,
            "height": display.height,
            "source": msg["source"],
            "published_at": pub.when if pub else None,
            "playlist_id": entry["id"],
            "playlist_name": entry["name"],
            "on_display": on_display,
            "displayed_playlist": pub.playlist_name if pub else None,
            "frames": frames,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "led_playlist/publish",
        vol.Required("entry_id"): str,
        vol.Optional("force", default=False): bool,
        vol.Optional("playlist"): dict,
        vol.Optional("playlist_id"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_publish(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    if (entry := _entry_for(display, connection, msg, msg.get("playlist_id"))) is None:
        return
    if "playlist" in msg:  # editor: save + publish in one round trip
        await display.async_set_playlist(msg["playlist"], entry["id"])
    try:
        info = await display.async_publish(force=msg["force"], reason="editor", playlist=entry["id"])
    except Exception as err:  # noqa: BLE001 - surface any failure to the UI
        _LOGGER.warning("Publish failed: %s", err)
        connection.send_error(msg["id"], "publish_failed", str(err))
        return
    connection.send_result(
        msg["id"], {**_library_result(display, entry), "info": info.as_dict()}
    )


@websocket_api.websocket_command(
    {vol.Required("type"): "led_playlist/fonts", vol.Required("entry_id"): str, vol.Optional("rescan", default=False): bool}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_fonts(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    connection.send_result(
        msg["id"],
        {"fonts": await display.async_list_fonts(msg["rescan"]), "fonts_dir": str(display.fonts_dir)},
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "led_playlist/font_google",
        vol.Required("entry_id"): str,
        vol.Required("family"): str,
        vol.Optional("weight", default=400): vol.All(int, vol.Range(min=100, max=900)),
        vol.Optional("italic", default=False): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_font_google(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    try:
        fonts = await display.async_add_google_font(msg["family"], msg["weight"], msg["italic"])
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "font_failed", str(err))
        return
    connection.send_result(msg["id"], {"fonts": fonts})


@websocket_api.websocket_command({vol.Required("type"): "led_playlist/images", vol.Required("entry_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_images(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    connection.send_result(
        msg["id"], {"images": await display.async_list_images(), "images_dir": str(display.images_dir)}
    )


@websocket_api.websocket_command(
    {vol.Required("type"): "led_playlist/image_palette", vol.Required("entry_id"): str, vol.Required("path"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_image_palette(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    connection.send_result(msg["id"], {"palette": await display.async_image_palette(msg["path"])})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "led_playlist/import_animation",
        vol.Required("entry_id"): str,
        vol.Required("path"): str,
        vol.Optional("options", default=dict): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_import_animation(hass: HomeAssistant, connection, msg: dict) -> None:
    """Convert a GIF to frames. The editor previews them and adds them to a playlist itself."""
    if (display := _display(hass, connection, msg)) is None:
        return
    try:
        result = await display.async_import_animation(msg["path"], msg["options"])
    except ValueError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {vol.Required("type"): "led_playlist/install_weather_icons", vol.Required("entry_id"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_install_weather_icons(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    added, updated, images = await display.async_install_weather_icons()
    connection.send_result(msg["id"], {"installed": added, "updated": updated, "images": images})


@websocket_api.websocket_command(
    {vol.Required("type"): "led_playlist/icon_search", vol.Required("entry_id"): str, vol.Optional("query", default=""): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_icon_search(hass: HomeAssistant, connection, msg: dict) -> None:
    """Material Design Icons matching a few words (name or keywords), with their SVG paths for the picker."""
    if (display := _display(hass, connection, msg)) is None:
        return
    connection.send_result(
        msg["id"],
        {"available": await display.async_icons_available(), "icons": await display.async_icon_search(msg["query"][:80])},
    )
