/* LED Playlist: editor panel (<led-playlist-panel>) + Lovelace card (<led-playlist-card>).
 * Vanilla web components in ES modules, no build step. Talks to the integration over the HA websocket
 * (hass.connection.sendMessagePromise), so it inherits HA auth. */

import { LedPlaylistPanel } from "./panel.js";
import { LedPlaylistCard } from "./card.js";

if (!customElements.get("led-playlist-panel")) customElements.define("led-playlist-panel", LedPlaylistPanel);
if (!customElements.get("led-playlist-card")) customElements.define("led-playlist-card", LedPlaylistCard);
window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "led-playlist-card")) {
  window.customCards.push({ type: "led-playlist-card", name: "LED Playlist", description: "Live preview of an LED Playlist display (frames cycle with their display times).", preview: false });
}
