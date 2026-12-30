"""LED Playlist: a WYSIWYG editor + MQTT publisher for HUB75 (RGB565) display playlists."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import voluptuous as vol
from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from . import model
from .const import DOMAIN, PANEL_URL_PATH, STATIC_URL
from .manager import LedDisplay
from .upload import ImageUploadView
from .websocket import async_register_websocket

_LOGGER = logging.getLogger(__name__)

type LedPlaylistConfigEntry = ConfigEntry[LedDisplay]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
FRONTEND_DIR = Path(__file__).parent / "frontend"
PLATFORMS = [Platform.SELECT]
SERVICE_PUBLISH = "publish"
SERVICE_PUBLISH_SCHEMA = vol.Schema(
    {
        vol.Optional("entry_id"): cv.string,
        vol.Optional("playlist"): cv.string,
        vol.Optional("force", default=False): cv.boolean,
    }
)


def _frontend_version() -> str:
    """A hash of every frontend file, put in the URL: the modules import each other by relative path, so a new
    release gets new addresses for all of them and no browser mixes old files with new ones."""
    digest = hashlib.sha256()
    for path in sorted(FRONTEND_DIR.rglob("*.js")):
        digest.update(path.relative_to(FRONTEND_DIR).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:12]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the (global) frontend, websocket API and service once."""
    static_url = f"{STATIC_URL}/{await hass.async_add_executor_job(_frontend_version)}"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(static_url, str(FRONTEND_DIR), cache_headers=False)]
    )
    module_url = f"{static_url}/led-playlist.js"
    # Loaded on every dashboard so the `custom:led-playlist-card` element is always defined.
    frontend.add_extra_js_url(hass, module_url)
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name="led-playlist-panel",
        module_url=module_url,
        sidebar_title="LED Playlist",
        sidebar_icon="mdi:led-strip-variant",
        require_admin=True,
        config={},
    )
    async_register_websocket(hass)
    hass.http.register_view(ImageUploadView(hass))

    async def _publish(call: ServiceCall) -> None:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if entry_id := call.data.get("entry_id"):
            entries = [e for e in entries if e.entry_id == entry_id]
            if not entries:
                raise HomeAssistantError(f"No loaded LED Playlist entry with id {entry_id}")
        ref = call.data.get("playlist")
        if ref:  # only displays that have a playlist with that name/id
            entries = [e for e in entries if model.find_playlist(e.runtime_data.library, ref)]
            if not entries:
                raise HomeAssistantError(f"No LED Playlist display has a playlist {ref!r}")
        for entry in entries:
            await entry.runtime_data.async_publish(force=call.data["force"], reason="service", playlist=ref)

    hass.services.async_register(DOMAIN, SERVICE_PUBLISH, _publish, SERVICE_PUBLISH_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: LedPlaylistConfigEntry) -> bool:
    from homeassistant.components import mqtt

    if not await mqtt.async_wait_for_mqtt_client(hass):
        raise ConfigEntryNotReady("MQTT integration is not set up")
    display = LedDisplay(hass, entry)
    await display.async_start()
    entry.runtime_data = display
    entry.async_on_unload(entry.add_update_listener(_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LedPlaylistConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        entry.runtime_data.async_stop()
    return unloaded


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
