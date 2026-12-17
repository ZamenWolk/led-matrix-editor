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


def async_register_websocket(hass: HomeAssistant) -> None:
    for handler in (
        ws_list,
        ws_get,
        ws_save,
        ws_render_frame,
        ws_preview,
        ws_publish,
        ws_fonts,
        ws_font_google,
        ws_images,
        ws_image_palette,
        ws_image_upload,
        ws_install_weather_icons,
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
    {vol.Required("type"): "led_playlist/get", vol.Required("entry_id"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_get(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    connection.send_result(
        msg["id"],
        {
            "title": display.entry.title,
            "width": display.width,
            "height": display.height,
            "playlist": display.playlist,
            "status": display.status(),
            "fonts": display.fonts.list(),
            "fonts_dir": str(display.fonts_dir),
            "images": await display.async_list_images(),
            "images_dir": str(display.images_dir),
            "weather_roles": display.weather_roles(),
        },
    )


@websocket_api.websocket_command(
    {vol.Required("type"): "led_playlist/save", vol.Required("entry_id"): str, vol.Required("playlist"): dict}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    playlist = await display.async_set_playlist(msg["playlist"])
    connection.send_result(msg["id"], {"playlist": playlist})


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
        vol.Required("type"): "led_playlist/preview",
        vol.Required("entry_id"): str,
        vol.Optional("source", default="published"): vol.In(["published", "draft"]),
    }
)
@websocket_api.async_response
async def ws_preview(hass: HomeAssistant, connection, msg: dict) -> None:
    """Frames for the Lovelace card (read-only, so dashboards for non-admins work).

    published: exactly what was last sent to the display (templates frozen at publish time)
    draft:     the saved playlist with templates evaluated now
    """
    if (display := _display(hass, connection, msg)) is None:
        return
    if msg["source"] == "published":
        frames = await display.async_published_preview()
    else:
        frames = [
            {"id": f["id"], "duration_ms": f["duration_ms"], "png": f["png"], "errors": f["errors"]}
            for f in await display.async_render_playlist()
        ]
    connection.send_result(
        msg["id"],
        {
            "width": display.width,
            "height": display.height,
            "source": msg["source"],
            "published_at": display.published.when if display.published else None,
            "frames": frames,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "led_playlist/publish",
        vol.Required("entry_id"): str,
        vol.Optional("force", default=False): bool,
        vol.Optional("playlist"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_publish(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    if "playlist" in msg:  # editor: save + publish in one round trip
        await display.async_set_playlist(msg["playlist"])
    try:
        info = await display.async_publish(force=msg["force"], reason="editor")
    except Exception as err:  # noqa: BLE001 - surface any failure to the UI
        _LOGGER.warning("Publish failed: %s", err)
        connection.send_error(msg["id"], "publish_failed", str(err))
        return
    connection.send_result(msg["id"], {"playlist": display.playlist, "status": display.status(), "info": info.as_dict()})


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
        vol.Required("type"): "led_playlist/image_upload",
        vol.Required("entry_id"): str,
        vol.Required("name"): str,
        vol.Required("data"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_image_upload(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    try:
        images = await display.async_upload_image(msg["name"], msg["data"])
    except ValueError as err:
        connection.send_error(msg["id"], "upload_failed", str(err))
        return
    connection.send_result(msg["id"], {"images": images})


@websocket_api.websocket_command(
    {vol.Required("type"): "led_playlist/install_weather_icons", vol.Required("entry_id"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_install_weather_icons(hass: HomeAssistant, connection, msg: dict) -> None:
    if (display := _display(hass, connection, msg)) is None:
        return
    added, images = await display.async_install_weather_icons()
    connection.send_result(msg["id"], {"installed": added, "images": images})
