"""A select entity per display: the playlist on the display. Choosing another one publishes it."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import LedPlaylistConfigEntry
from .const import DOMAIN
from .manager import LedDisplay


async def async_setup_entry(
    hass: HomeAssistant, entry: LedPlaylistConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([LedPlaylistSelect(entry.runtime_data)])


class LedPlaylistSelect(SelectEntity):
    """Options are the playlist names of the display; the state is the playlist that is on it."""

    _attr_has_entity_name = True
    _attr_translation_key = "playlist"
    _attr_should_poll = False
    _attr_icon = "mdi:playlist-play"

    def __init__(self, display: LedDisplay) -> None:
        self._display = display
        self._attr_unique_id = f"{display.entry.entry_id}_playlist"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, display.entry.entry_id)},
            name=display.entry.title,
            manufacturer="LED Playlist",
            model=f"{display.width}x{display.height} LED matrix",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._display.async_add_listener(self.async_write_ha_state))

    @property
    def options(self) -> list[str]:
        return [p["name"] for p in self._display.library["playlists"]]

    @property
    def current_option(self) -> str | None:
        """The playlist on the display; None until something is published, or after it was deleted."""
        active = self._display.active
        return active["name"] if active else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        status = self._display.status()
        return {
            "playlist_id": status["playlist_id"],
            "version": status["version"],
            "published_at": status["published_at"],
            "frames": status["frames"],
            "device_version": status["device_version"],
            "in_sync": status["in_sync"],
        }

    async def async_select_option(self, option: str) -> None:
        try:
            await self._display.async_publish(reason="service", playlist=option)
        except (LookupError, RuntimeError) as err:
            raise HomeAssistantError(str(err)) from err
