"""The saved playlists of a display: look up, create, rename, delete."""

from __future__ import annotations

from typing import Any

from . import model


class PlaylistLibrary:
    """Mixed into LedDisplay, which provides the entry, the size, the stores, ``published`` and ``_changed``."""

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
