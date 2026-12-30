// The editor panel: its state, and the operations the views and input modules call.
import { render as renderInto } from "./vendor/lit.js";
import { WS, esc, errText } from "./util.js";
import { playOrder } from "./playlist.js";
import { PANEL_HTML } from "./template.js";
import { frameList } from "./views/frame-list.js";
import { frameProps } from "./views/frame-props.js";
import { layerList } from "./views/layer-list.js";
import { layerProps } from "./views/layer-props.js";
import { paletteSource } from "./views/image-layer.js";
import { handleKey } from "./keys.js";
import { toolbarMethods } from "./panel/toolbar.js";
import { historyMethods } from "./panel/history.js";
import { framesMethods } from "./panel/frames.js";
import { layersMethods } from "./panel/layers.js";
import { previewMethods } from "./panel/preview.js";

/* ============================================================== Panel */
// Home Assistant destroys the panel when you open another page, without the browser leaving: unsaved work is kept
// here (display id -> editor state) and picked up by the next panel.
const drafts = new Map();
window.addEventListener("beforeunload", (e) => { if (drafts.size) { e.preventDefault(); e.returnValue = ""; } });

export class LedPlaylistPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._narrow = false;
    this.entries = [];
    this.entryId = null;
    this.w = 128;
    this.h = 64;
    this.playlist = { frames: [] };
    this.playlists = [];
    this.playlistId = null;
    this.frameIdx = 0;
    this.layerId = null;
    this.tool = "pencil";
    this.color = "#ffffff";
    this.recent = [];
    this.brush = 1;
    this.led = true;
    this.grid = false;
    this.fillAll = false;
    this.zoom = "fit";
    this.fonts = [];
    this.fontsDir = "";
    this.images = [];
    this.imagesDir = "";
    this.roles = {};
    this.showRoles = false;
    this.extraColours = new Map(); // layer id -> source colours added by hand
    this.iconSearch = null;
    this.renders = new Map(); // frame id -> last server render {stamp, png, boxes, errors, resolved}, shown until a newer one is in
    this.palettes = new Map(); // image path -> its colours
    this._palettesAsked = new Set();
    this.boxes = {};
    this.errors = {};
    this.resolved = {};
    this.pix = new Map(); // layer id -> canvas (working copy of pixel layers)
    this.dirtyPix = new Set();
    this.undoStack = [];
    this.redoStack = [];
    this._lastKey = null;
    this._lastT = 0;
    this._seq = 0;
    this.dirty = false;
    this.comp = document.createElement("canvas");
    this._built = false;
  }

  connectedCallback() {
    drafts.delete(this.entryId); // the same element put back: it still has its state
    this._onKey ||= (e) => { if (this._built) handleKey(this, e); };
    this._onUnload ||= (e) => { if (this.dirty) { e.preventDefault(); e.returnValue = ""; } };
    window.addEventListener("keydown", this._onKey);
    window.addEventListener("beforeunload", this._onUnload);
  }
  disconnectedCallback() {
    // a panel that left the page must not keep reacting to Ctrl+S or Ctrl+Z
    window.removeEventListener("keydown", this._onKey);
    window.removeEventListener("beforeunload", this._onUnload);
    if (!this.dirty || !this.playlistId) return;
    this.syncPixels();
    const { playlistId, playlist, frameIdx, layerId, undoStack, redoStack } = this;
    drafts.set(this.entryId, { playlistId, playlist, frameIdx, layerId, undoStack, redoStack });
  }

  set hass(h) {
    const first = !this._hass;
    this._hass = h;
    if (this._menu) this._menu.hass = h;
    if (first) this._init();
  }
  set narrow(v) { this._narrow = v; if (this._menu) this._menu.narrow = v; }
  set route(_) {}
  set panel(_) {}

  get frame() { return this.playlist.frames[this.frameIdx]; }
  get layer() { return this.frame?.layers.find((l) => l.id === this.layerId) || null; }
  $(id) { return this.shadowRoot.getElementById(id); }

  hassFetch(url, init) { return this._hass.fetchWithAuth(url, init); }
  ws(type, payload = {}) {
    return this._hass.connection.sendMessagePromise({ type: WS + type, ...payload });
  }

  /* ----------------------------------------------------------- bootstrap */
  async _init() {
    this._build();
    try {
      this.entries = await this.ws("list");
    } catch (e) {
      this.status("Cannot reach the LED Playlist integration: " + errText(e), "err");
      return;
    }
    const sel = this.$("display");
    sel.innerHTML = this.entries.map((e) => `<option value="${esc(e.entry_id)}">${esc(e.title)} (${e.width}x${e.height})</option>`).join("");
    if (!this.entries.length) {
      this.$("stage").innerHTML = `<p style="padding:24px">No display configured yet. Add one under <b>Settings, Devices &amp; services, Add integration, LED Playlist</b>.</p>`;
      return;
    }
    const saved = localStorage.getItem("led_playlist_entry");
    const id = this.entries.some((e) => e.entry_id === saved) ? saved : this.entries[0].entry_id;
    sel.value = id;
    await this.loadEntry(id);
  }

  async loadEntry(id, playlistId) {
    this.entryId = id;
    localStorage.setItem("led_playlist_entry", id);
    const draft = drafts.get(id);
    const want = playlistId || draft?.playlistId || localStorage.getItem("led_playlist_pl_" + id);
    let res;
    try {
      res = await this.ws("get", { entry_id: id, ...(want ? { playlist_id: want } : {}) });
    } catch (e) {
      if (!want) throw e;
      res = await this.ws("get", { entry_id: id }); // remembered playlist was deleted
    }
    this.playlists = res.playlists || [];
    this.playlistId = res.playlist_id;
    localStorage.setItem("led_playlist_pl_" + id, this.playlistId);
    this.renderPlaylistSelect();
    this.w = res.width;
    this.h = res.height;
    this.comp.width = this.w;
    this.comp.height = this.h;
    this.playlist = res.playlist;
    this.fonts = res.fonts;
    this.fontsDir = res.fonts_dir;
    this.images = res.images || [];
    this.imagesDir = res.images_dir || "";
    this.roles = res.weather_roles || {};
    this.iconsAvailable = res.icons_available !== false;
    this.frameIdx = 0;
    this.layerId = null;
    this.pix.clear();
    this.dirtyPix.clear();
    this.undoStack = [];
    this.redoStack = [];
    this.renders.clear();
    this.palettes.clear();
    this.setDirty(false);
    this._showStatus(res.status);
    drafts.delete(id);
    if (draft && draft.playlistId === this.playlistId) {
      const { playlist, frameIdx, layerId, undoStack, redoStack } = draft;
      Object.assign(this, { playlist, frameIdx, layerId, undoStack, redoStack });
      this.setDirty(true);
      this.status("Your unsaved changes are back. Save to keep them, or reload the page to drop them.", "ok");
    }
    await this.selectFrame(this.frameIdx, true);
    this._ensureThumbs();
  }

  /* --------------------------------------------------------------- DOM */
  _build() {
    if (this._built) return;
    this._built = true;
    this.shadowRoot.innerHTML = PANEL_HTML;
    // the side-by-side layout sizes its left column from the height the header ends up with
    const hdr = this.shadowRoot.querySelector("header");
    if (typeof ResizeObserver === "function") new ResizeObserver(() => this.style.setProperty("--hdr", hdr.offsetHeight + "px")).observe(hdr);
    this._menu = this.shadowRoot.querySelector("ha-menu-button");
    if (this._menu) { this._menu.hass = this._hass; this._menu.narrow = this._narrow; }
    this._bind();
  }

  /* ------------------------------------------------------------- status */
  status(msg, kind = "") { const s = this.$("status"); s.textContent = msg; s.className = kind; s.title = msg; }
  _showStatus(st) {
    if (!st) return;
    let t = st.version ? `On display: ${st.playlist_name ? st.playlist_name + " " : ""}${st.version}` : "Not published yet";
    if (st.frames) t += `, ${st.frames} frame(s), ${(st.bytes / 1024).toFixed(1)} KB`;
    if (st.device_version != null) t += st.in_sync ? " | display in sync" : ` | display reports ${st.device_version}`;
    this.status(t, st.in_sync === false ? "err" : "");
  }
  setDirty(d) { this.dirty = d; this._syncToolbar(); }

  /* -------------------------------------------------------------- panels */
  /** Bring the frame list and both property panels up to date; only what changed is touched in the page. */
  render() {
    if (!this.frame) return;
    this._fillEntityList();
    renderInto(frameList(this), this.$("frames"));
    renderInto(frameProps(this), this.$("frameProps"));
    renderInto(layerList(this), this.$("layerList"));
    renderInto(layerProps(this), this.$("layerProps"));
    const fr = this.playlist.frames, spans = this.spans();
    const total = playOrder(fr.length, spans).reduce((sum, i) => sum + fr[i].duration_ms, 0);
    this.$("loopInfo").textContent = `${fr.length} frame(s)${spans.length ? `, ${spans.length} repeat group(s)` : ""}, loop ${(total / 1000).toFixed(1)} s`;
    this._loadPalette();
  }
  _fillEntityList() {
    const list = this.$("ents");
    if (list.childElementCount || !this._hass) return;
    list.innerHTML = Object.keys(this._hass.states).sort().slice(0, 4000).map((e) => `<option value="${esc(e)}">`).join("");
  }
  /** Fetch the colours of the selected image, once per file. */
  async _loadPalette() {
    const l = this.layer;
    if (l?.type !== "image") return;
    const path = paletteSource(this, l);
    if (!path || this.palettes.has(path) || this._palettesAsked.has(path)) return;
    this._palettesAsked.add(path);
    try { this.palettes.set(path, (await this.ws("image_palette", { entry_id: this.entryId, path })).palette); } catch (_) { this.palettes.set(path, []); }
    this._palettesAsked.delete(path);
    this.render();
  }

  /* --------------------------------------------------------- save / publish */
  /** Resolves to true when the playlist is stored. */
  async save() {
    this.syncPixels();
    try {
      await this.ws("save", { entry_id: this.entryId, playlist_id: this.playlistId, playlist: this.playlist });
      this.setDirty(false);
      this._noteFrames();
      this.status("Saved", "ok");
      return true;
    } catch (e) { this.status("Save failed: " + errText(e), "err"); return false; }
  }
  _noteFrames() {
    const p = this.playlists.find((x) => x.id === this.playlistId);
    if (p) p.frames = this.playlist.frames.length;
  }
  renderPlaylistSelect() {
    const sel = this.$("plsel");
    sel.innerHTML = this.playlists.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}${p.active ? " (on display)" : ""}</option>`).join("");
    sel.value = this.playlistId;
    const cur = this.playlists.find((p) => p.id === this.playlistId);
    this.$("publish").title = `Save, render and send ${cur ? '"' + cur.name + '"' : "this playlist"} to the display over MQTT (replaces what is on it)`;
  }
  async switchPlaylist(id) {
    if (!id || id === this.playlistId) return;
    if (this.dirty && !(await this.save())) { this.$("plsel").value = this.playlistId; return; }
    try { await this.loadEntry(this.entryId, id); } catch (e) { this.status(errText(e), "err"); }
  }
  async _publish(force = false) {
    this.syncPixels();
    this.status("Publishing…");
    this.$("publish").disabled = true;
    try {
      const r = await this.ws("publish", { entry_id: this.entryId, playlist_id: this.playlistId, playlist: this.playlist, force });
      this.setDirty(false);
      this.playlists = r.playlists || this.playlists;
      this.renderPlaylistSelect();
      const i = r.info;
      const enc = i.encodings.filter((e) => e === 1).length;
      const base = i.skipped ? `Unchanged (version ${i.version}), nothing sent. Shift+click to force.` : `Published "${i.playlist_name}" ${i.version}: ${i.frames} frame(s), ${(i.bytes / 1024).toFixed(1)} KB (${enc} RLE)`;
      const w = i.warnings || [];
      this.status(w.length ? `${base} | ${w.length} warning(s): ${w.join(" ; ")}` : base, w.length ? "err" : "ok");
    } catch (e) { this.status("Publish failed: " + errText(e), "err"); }
    this.$("publish").disabled = false;
  }
}

Object.assign(LedPlaylistPanel.prototype, toolbarMethods, historyMethods, framesMethods, layersMethods, previewMethods);
