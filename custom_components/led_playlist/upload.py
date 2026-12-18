"""Image upload over plain HTTP.

The websocket API cannot carry a phone photo (HA limits a message to about 4 MiB, and base64 adds a third),
so the editor POSTs the raw file to this view with its normal login. Admins only, like the websocket commands.
"""

from __future__ import annotations

from http import HTTPStatus

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import Unauthorized

from .const import DOMAIN


class ImageUploadView(HomeAssistantView):
    """POST /api/led_playlist/image_upload/<entry_id>?name=<path in the images folder>, body = the file."""

    url = "/api/led_playlist/image_upload/{entry_id}"
    name = "api:led_playlist:image_upload"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def post(self, request: web.Request, entry_id: str) -> web.Response:
        if not request["hass_user"].is_admin:
            raise Unauthorized()
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.state.value != "loaded":
            return self.json_message("Unknown or not loaded LED Playlist display", HTTPStatus.NOT_FOUND)
        data = await request.read()  # HA's server refuses bodies over 16 MiB before we get here
        try:
            images = await entry.runtime_data.async_upload_image(request.query.get("name", ""), data)
        except ValueError as err:
            return self.json_message(str(err), HTTPStatus.BAD_REQUEST)
        return self.json({"images": images})
