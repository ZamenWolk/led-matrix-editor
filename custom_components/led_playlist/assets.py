"""The files the editor offers: icons, images and fonts."""

from __future__ import annotations

from pathlib import Path

from . import animation
from .fonts import download_google_font
from .images import WEATHER_ROLES


class DisplayAssets:
    """Mixed into LedDisplay, which provides ``hass``, the size and the font, image and icon stores."""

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
