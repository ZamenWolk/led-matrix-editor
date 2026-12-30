// The editor panel: its state, and the operations the views and input modules call.
import { render as renderInto } from "./vendor/lit.js";
import { WS, SCALE, SIDE_BY_SIDE, uid, esc, clamp, loadImage, eachLimit, PARALLEL_RENDERS, errText } from "./util.js";
import { clampTimes, copyName, fitToDisplay, fixGroups, groupSpans, moveFrame, newLayer, playOrder, removeFrame } from "./playlist.js";
import { paintDisplay } from "./display.js";
import { PANEL_HTML } from "./template.js";
import { frameList } from "./views/frame-list.js";
import { frameProps } from "./views/frame-props.js";
import { layerList } from "./views/layer-list.js";
import { layerProps } from "./views/layer-props.js";
import { paletteSource } from "./views/image-layer.js";
import { bindSteppers } from "./steppers.js";
import { bindCanvas } from "./canvas.js";
import { handleKey } from "./keys.js";
import { openPlayer } from "./player.js";
import { openPlaylists } from "./dialogs/playlists.js";
import { openImages } from "./dialogs/images.js";
import { openGif } from "./dialogs/gif.js";
import { openFonts } from "./dialogs/fonts.js";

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

  _bind() {
    const $ = (id) => this.$(id);
    $("display").addEventListener("change", async (e) => {
      const next = e.target.value;
      if (this.dirty && !(await this.save())) { e.target.value = this.entryId; return; } // never drop edits silently
      this.loadEntry(next).catch((er) => this.status(errText(er), "err"));
    });
    $("plsel").addEventListener("change", (e) => this.switchPlaylist(e.target.value));
    $("plBtn").onclick = () => openPlaylists(this);
    $("undo").onclick = () => this.undo();
    $("redo").onclick = () => this.redo();
    $("save").onclick = () => this.save();
    $("play").onclick = () => openPlayer(this);
    $("publish").onclick = (e) => this._publish(e.shiftKey);
    $("addFrame").onclick = () => this._addFrame();
    $("dupFrame").onclick = () => this._dupFrame();
    $("delFrame").onclick = () => this._delFrame();
    $("frameUp").onclick = () => this._moveFrame(this.frameIdx, this.frameIdx - 1);
    $("frameDown").onclick = () => this._moveFrame(this.frameIdx, this.frameIdx + 1);
    $("addPixels").onclick = () => this._addLayer("pixels");
    $("addText").onclick = () => this._addLayer("text");
    $("addImage").onclick = () => this._addLayer("image");
    $("addIcon").onclick = () => this._addLayer("icon");
    $("imagesBtn").onclick = () => openImages(this);
    $("gifBtn").onclick = () => openGif(this);
    $("fontsBtn").onclick = () => openFonts(this);
    $("tools").addEventListener("click", (e) => { const t = e.target.closest("[data-tool]"); if (t) this.setTool(t.dataset.tool); });
    $("fillAll").onchange = (e) => (this.fillAll = e.target.checked);
    const setBrush = (v) => {
      const n = clamp(Math.round(Number(v)) || 1, 1, 32);
      this.brush = n;
      $("brush").value = n;
      $("brushNum").value = n;
    };
    $("brush").oninput = (e) => setBrush(e.target.value);
    $("brushNum").oninput = (e) => { if (e.target.value !== "") { this.brush = clamp(Math.round(Number(e.target.value)) || 1, 1, 32); $("brush").value = this.brush; } };
    $("brushNum").onchange = (e) => setBrush(e.target.value);
    $("color").oninput = (e) => this.setColor(e.target.value, false);
    $("color").onchange = (e) => this.setColor(e.target.value, true);
    $("ledToggle").onclick = () => { this.led = !this.led; this.paint(); this._syncToolbar(); };
    $("gridToggle").onclick = () => { this.grid = !this.grid; if (this.grid) this.led = false; this.paint(); this._syncToolbar(); };
    bindSteppers(this.shadowRoot);
    $("zoom").onchange = (e) => { this.zoom = e.target.value; this._applyZoom(); };
    for (const q of ["(max-width:900px)", SIDE_BY_SIDE]) window.matchMedia(q).addEventListener("change", () => this._applyZoom()); // rotate / resize
    $("swatches").addEventListener("click", (e) => { const s = e.target.closest("[data-c]"); if (s) this.setColor(s.dataset.c, true); });
    this._bindDrag();
    bindCanvas(this);
    this._syncToolbar();
    this._renderSwatches();
  }

  /* ------------------------------------------------------------- toolbar */
  setTool(t) {
    this.tool = t;
    // "pan" hands one-finger drags to the browser, so a zoomed preview can be scrolled; every other tool keeps them
    this.$("cv").style.touchAction = t === "pan" ? "pan-x pan-y" : "none";
    this._syncToolbar(); this.paint();
  }
  _syncToolbar() {
    this.shadowRoot.querySelectorAll("[data-tool]").forEach((b) => b.classList.toggle("active", b.dataset.tool === this.tool));
    this.$("ledToggle").classList.toggle("active", this.led);
    this.$("gridToggle").classList.toggle("active", this.grid);
    this.$("color").value = this.color;
    this.$("undo").disabled = !this.undoStack.length;
    this.$("redo").disabled = !this.redoStack.length;
    this.$("save").textContent = this.dirty ? "Save *" : "Save";
    this.$("cv").style.cursor = this.tool === "move" ? "move" : "crosshair";
  }
  setColor(c, remember) {
    this.color = c.toLowerCase();
    this.$("color").value = this.color;
    if (remember && !this.recent.includes(this.color)) {
      this.recent.unshift(this.color);
      this.recent = this.recent.slice(0, 14);
      this._renderSwatches();
    }
    if (this.tool === "picker") this.setTool("pencil");
  }
  _renderSwatches() {
    const base = ["#000000", "#ffffff", "#ff0000", "#00ff00", "#0000ff", "#ffff00", "#00ffff", "#ff00ff", "#ff8000", "#808080"];
    this.$("swatches").innerHTML = [...base, ...this.recent].map((c) => `<button class="sw" data-c="${c}" style="background:${c}" title="${c}"></button>`).join("");
  }
  _applyZoom() {
    const cv = this.$("cv");
    // stacked layout: fit the preview to the width and to ~45% of the height, so it never hides the rest
    const stacked = window.matchMedia("(max-width:900px)").matches;
    const sideBySide = window.matchMedia(SIDE_BY_SIDE).matches; // phone held sideways: the preview has its own column
    if (this.zoom === "fit") { cv.style.width = stacked && !sideBySide ? `min(100%, ${(44 * this.w / this.h).toFixed(1)}vh)` : "100%"; cv.style.maxWidth = "1100px"; }
    else { cv.style.width = this.zoom + "px"; cv.style.maxWidth = "none"; }
    cv.style.aspectRatio = `${this.w} / ${this.h}`;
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

  /* -------------------------------------------------------- undo / redo */
  _snapshot() { this.syncPixels(); return JSON.stringify({ p: this.playlist, f: this.frameIdx, l: this.layerId }); }
  pushUndo() {
    this.undoStack.push(this._snapshot());
    if (this.undoStack.length > 60) this.undoStack.shift();
    this.redoStack = [];
    this._syncToolbar();
  }
  /** The next change starts an undo step of its own. */
  endUndoStep() { this._lastKey = null; }
  /** Run a model change; consecutive changes with the same key within 1.2 s share one undo step. */
  mutate(key, fn, { immediate = false } = {}) {
    const now = Date.now();
    if (key !== this._lastKey || now - this._lastT > 1200) this.pushUndo();
    this._lastKey = key;
    this._lastT = now;
    fn();
    this.setDirty(true);
    this.requestRender(immediate);
  }
  async _restore(json) {
    const s = JSON.parse(json);
    this.playlist = s.p;
    this.frameIdx = clamp(s.f, 0, this.playlist.frames.length - 1);
    this.layerId = s.l;
    this.pix.clear();
    this.dirtyPix.clear();
    this._lastKey = null;
    this.shadowRoot.activeElement?.blur(); // a field being typed in would keep its old value
    this.setDirty(true);
    await this.selectFrame(this.frameIdx, true);
    this._ensureThumbs();
  }
  async undo() { if (!this.undoStack.length) return; this.redoStack.push(this._snapshot()); await this._restore(this.undoStack.pop()); this._syncToolbar(); }
  async redo() { if (!this.redoStack.length) return; this.undoStack.push(this._snapshot()); await this._restore(this.redoStack.pop()); this._syncToolbar(); }

  /* ---------------------------------------------------------- pixel store */
  async ensurePixelCanvases(frame) {
    for (const l of frame.layers) {
      if (l.type !== "pixels" || this.pix.has(l.id)) continue;
      const c = document.createElement("canvas");
      c.width = this.w; c.height = this.h;
      const ctx = c.getContext("2d", { willReadFrequently: true });
      ctx.imageSmoothingEnabled = false;
      this.pix.set(l.id, c);
      try { ctx.drawImage(await loadImage(l.png), 0, 0); } catch (_) { /* blank layer */ }
    }
  }
  syncPixels() {
    for (const id of this.dirtyPix) {
      const c = this.pix.get(id);
      for (const f of this.playlist.frames) { const l = f.layers.find((x) => x.id === id); if (l && c) l.png = c.toDataURL("image/png"); }
    }
    this.dirtyPix.clear();
  }
  activePixelLayer(create = true) {
    let l = this.layer;
    if (l && l.type === "pixels") return l;
    l = [...this.frame.layers].reverse().find((x) => x.type === "pixels");
    if (l) { this.layerId = l.id; this.render(); return l; }
    if (!create) return null;
    return this._addLayer("pixels", true);
  }

  /* --------------------------------------------------------------- repeat groups */
  spans() { return groupSpans(this.playlist); }
  fixGroups() { fixGroups(this.playlist); }
  groups() { return (this.playlist.groups ||= []); }
  makeGroup(a, b, times) {
    if (!(a >= 0 && b < this.playlist.frames.length && a <= b)) { this.status("Pick an existing range of frames", "err"); return; }
    if (this.spans().some((s) => a <= s.b && b >= s.a)) { this.status("Those frames are already in a repeat group", "err"); return; }
    this.pushUndo();
    const fr = this.playlist.frames;
    this.groups().push({ first: fr[a].id, last: fr[b].id, times: clampTimes(times) });
    this.fixGroups();
    this.rangeFrom = null;
    this.setDirty(true);
    this.render();
  }
  ungroup(group) {
    this.pushUndo();
    this.playlist.groups = this.groups().filter((g) => g !== group);
    this.setDirty(true);
    this.render();
  }
  setGroupTimes(group, times) {
    this.mutate(`group:${group.first}:times`, () => { group.times = clampTimes(times); });
    this.render();
  }

  /* --------------------------------------------------------------- frames */
  async selectFrame(i, keepLayer = false, extend = false) {
    this.rangeFrom = extend ? (this.rangeFrom ?? this.frameIdx) : null; // shift-click: the range for a new repeat group
    this.syncPixels();
    this.frameIdx = clamp(i, 0, this.playlist.frames.length - 1);
    const f = this.frame;
    await this.ensurePixelCanvases(f);
    if (!keepLayer || !f.layers.some((l) => l.id === this.layerId)) {
      this.layerId = (f.layers.find((l) => l.type === "text") || f.layers[f.layers.length - 1] || {}).id || null;
    }
    const last = this.renders.get(f.id);
    this.boxes = structuredClone(last?.boxes || {}); this.errors = last?.errors || {}; this.resolved = last?.resolved || {};
    if (last) { try { this.comp.getContext("2d").drawImage(await loadImage(last.png), 0, 0); } catch (_) {} }
    this.render();
    this._applyZoom(); this.paint(); this.requestRender(true);
  }
  _emptyPng() {
    const c = document.createElement("canvas"); c.width = this.w; c.height = this.h;
    return c.toDataURL("image/png");
  }
  _newLayer(type) { return newLayer(type, { id: uid(), width: this.w, png: type === "pixels" ? this._emptyPng() : undefined }); }
  _blankFrame(name) { return { id: uid(), name, duration_ms: 3000, background: "#000000", layers: [this._newLayer("pixels")] }; }
  _addFrame() {
    this.pushUndo();
    const f = this._blankFrame(`Frame ${this.playlist.frames.length + 1}`);
    f.duration_ms = this.frame?.duration_ms || 3000;
    this.playlist.frames.splice(this.frameIdx + 1, 0, f);
    this.setDirty(true);
    this.selectFrame(this.frameIdx + 1);
  }
  _dupFrame() {
    this.pushUndo();
    const copy = JSON.parse(JSON.stringify(this.frame));
    copy.id = uid(); copy.name = copyName(copy.name, this.playlist.frames.map((f) => f.name));
    const ids = new Map(copy.layers.map((l) => [l.id, (l.id = uid())]));
    const last = this.renders.get(this.frame.id);
    if (last) {
      const moved = (o) => Object.fromEntries(Object.entries(o || {}).map(([k, v]) => [ids.get(k) || k, v]));
      this.renders.set(copy.id, { png: last.png, boxes: moved(last.boxes), errors: moved(last.errors), resolved: moved(last.resolved) });
    }
    this.playlist.frames.splice(this.frameIdx + 1, 0, copy);
    this.setDirty(true);
    this.selectFrame(this.frameIdx + 1);
  }
  _delFrame() {
    if (this.playlist.frames.length < 2) { this.status("A playlist needs at least one frame", "err"); return; }
    this.pushUndo();
    removeFrame(this.playlist, this.frameIdx);
    this.setDirty(true);
    this.selectFrame(Math.min(this.frameIdx, this.playlist.frames.length - 1));
  }
  _moveFrame(from, to) {
    const n = this.playlist.frames.length;
    if (from === to || to < 0 || to >= n) return;
    this.pushUndo();
    moveFrame(this.playlist, from, to);
    this.frameIdx = to;
    this.setDirty(true);
    this.render();
  }
  setFrame(key, value) {
    const frame = this.frame;
    this.mutate(`frame:${frame.id}:${key}`, () => { frame[key] = value; }, { immediate: key === "background" });
    this.render();
  }
  setAllDurations() {
    this.mutate("alldur", () => this.playlist.frames.forEach((f) => (f.duration_ms = this.frame.duration_ms)));
    this.render();
  }
  _bindDrag() {
    const list = this.$("frames");
    let from = null;
    list.addEventListener("dragstart", (e) => { const f = e.target.closest("[data-i]"); if (f) { from = Number(f.dataset.i); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(from)); } });
    list.addEventListener("dragover", (e) => { const f = e.target.closest("[data-i]"); if (f && from !== null) { e.preventDefault(); list.querySelectorAll(".dragover").forEach((x) => x.classList.remove("dragover")); f.classList.add("dragover"); } });
    list.addEventListener("drop", (e) => { const f = e.target.closest("[data-i]"); e.preventDefault(); if (f && from !== null) this._moveFrame(from, Number(f.dataset.i)); from = null; });
    list.addEventListener("dragend", () => { from = null; list.querySelectorAll(".dragover").forEach((x) => x.classList.remove("dragover")); });
  }
  /** Render the frames that have no picture yet, or changed since theirs (after an undo). Old pictures stay up meanwhile. */
  async _ensureThumbs() {
    const token = (this._thumbToken = (this._thumbToken || 0) + 1);
    const stale = this.playlist.frames.filter((f) => this.renders.get(f.id)?.stamp !== JSON.stringify(f));
    try {
      await eachLimit(stale, PARALLEL_RENDERS, async (f) => {
        if (token !== this._thumbToken) return;
        await this.ensurePixelCanvases(f);
        const stamp = JSON.stringify(f);
        const r = await this.ws("render_frame", { entry_id: this.entryId, frame: f });
        if (token !== this._thumbToken) return;
        this.renders.set(f.id, { ...r, stamp });
        this.render();
      });
    } catch (_) { /* the preview reports errors, a missing thumbnail is enough here */ }
  }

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
  /** The image files changed: their colours have to be read again. */
  setImages(images) {
    this.images = images;
    this.palettes.clear();
    this.render();
  }

  /* ---------------------------------------------------- layer properties */
  selectLayer(id) {
    this.layerId = id;
    this.render();
    this.paint();
  }
  setLayer(key, value) {
    const l = this.layer;
    const immediate = ["font", "path", "icon", "fallback", "fit", "resize"].includes(key);
    this.mutate(`layer:${l.id}:${key}`, () => { l[key] = value; }, { immediate });
    const box = this.boxes[l.id];
    if (l.type === "image" && key === "fit" && value !== "scale" && box) { // start from the size it has now
      this.mutate(`layer:${l.id}:size`, () => { l.w = clamp(box[2], 1, 1024); l.h = clamp(box[3], 1, 1024); }, { immediate });
    }
    this.render();
  }
  pickFile(key, file) {
    const l = this.layer;
    if (!l || !file) return;
    this.mutate(`pick:${l.id}:${key}`, () => {
      l[key] = file;
      if (key === "path") fitToDisplay(l, this.images.find((i) => i.id === file), this.w, this.h);
    }, { immediate: true });
    this.render();
  }
  /** Replace colour `source` of the selected image by `colour`; the same colour means no replacement. */
  recolor(source, colour) {
    const l = this.layer, to = colour.toLowerCase();
    if (to === source && !(l.recolor && source in l.recolor)) return;
    this.mutate(`recolor:${l.id}:${source}`, () => {
      l.recolor ||= {};
      if (to === source) delete l.recolor[source];
      else l.recolor[source] = to;
    });
    this.render();
  }
  addSourceColour(colour) {
    const id = this.layer.id;
    this.extraColours.set(id, new Set([...(this.extraColours.get(id) || []), colour.toLowerCase()]));
    this.render();
  }
  toggleRoles() {
    this.showRoles = !this.showRoles;
    this.render();
  }

  /* --------------------------------------------------------------- layers */
  _addLayer(type, silent = false) {
    if (!silent) this.pushUndo();
    const l = this._newLayer(type);
    this.frame.layers.push(l);
    this.layerId = l.id;
    if (type === "pixels") { const c = document.createElement("canvas"); c.width = this.w; c.height = this.h; this.pix.set(l.id, c); c.getContext("2d", { willReadFrequently: true }); }
    this.setDirty(true);
    this.render(); this.requestRender(true);
    return l;
  }
  layerAction(id, act) {
    const layers = this.frame.layers;
    const i = layers.findIndex((l) => l.id === id);
    if (i < 0) return;
    if (act === "vis") { this.pushUndo(); layers[i].visible = !layers[i].visible; }
    else if (act === "up" || act === "down") {
      const j = act === "up" ? i + 1 : i - 1; // list is shown top first: "up" = later in the array
      if (j < 0 || j >= layers.length) return;
      this.pushUndo(); [layers[i], layers[j]] = [layers[j], layers[i]];
    } else if (act === "del") {
      this.pushUndo(); layers.splice(i, 1);
      if (this.layerId === id) this.layerId = (layers[Math.min(i, layers.length - 1)] || {}).id || null;
    } else if (act === "dup") {
      this.syncPixels(); this.pushUndo();
      const c = JSON.parse(JSON.stringify(layers[i])); c.id = uid(); c.name = copyName(c.name, layers.map((l) => l.name));
      layers.splice(i + 1, 0, c); this.layerId = c.id;
      this.ensurePixelCanvases(this.frame);
    } else return;
    this.setDirty(true);
    this.render(); this.requestRender(true);
  }
  clearLayer() {
    const l = this.activePixelLayer(false);
    if (!l) return;
    this.pushUndo();
    const c = this.pix.get(l.id);
    c.getContext("2d").clearRect(0, 0, this.w, this.h);
    this.dirtyPix.add(l.id); this.setDirty(true); this.requestRender(true);
  }

  /* -------------------------------------------------------------- render */
  requestRender(immediate = false) {
    clearTimeout(this._rt);
    this._rt = setTimeout(() => this._doRender(), immediate ? 0 : 120);
  }
  async _doRender() {
    if (!this.frame) return;
    const seq = ++this._seq;
    this.syncPixels();
    const frame = this.frame;
    const stamp = JSON.stringify(frame), sent = new Map(frame.layers.map((l) => [l.id, [l.x, l.y]]));
    try {
      const res = await this.ws("render_frame", { entry_id: this.entryId, frame });
      if (seq !== this._seq || frame !== this.frame) return;
      // a layer dragged on since the request keeps its box under the pointer
      for (const l of frame.layers) { const b = res.boxes[l.id], at = sent.get(l.id); if (b && at && l.type !== "pixels") { b[0] += l.x - at[0]; b[1] += l.y - at[1]; } }
      this.boxes = res.boxes; this.errors = res.errors; this.resolved = res.resolved;
      this.comp.getContext("2d").drawImage(await loadImage(res.png), 0, 0);
      this.renders.set(frame.id, { ...res, boxes: structuredClone(res.boxes), stamp });
      this.render();
      this.paint();
    } catch (e) {
      this.status("Preview failed: " + errText(e), "err");
    }
  }
  /** While something is dragged: render again as soon as the last render is back, one request at a time. */
  async renderWhileDragging() {
    this._dragAgain = true;
    if (this.dragBusy) return;
    this.dragBusy = true;
    clearTimeout(this._rt);
    while (this._dragAgain) { this._dragAgain = false; await this._doRender(); }
    this.dragBusy = false;
  }
  paint() {
    const cv = this.$("cv");
    if (!cv || !this.frame) return;
    paintDisplay(cv, this.comp, this.w, this.h, { led: this.led, grid: this.grid });
    const ctx = cv.getContext("2d");
    const drawBox = (b, strong) => {
      ctx.strokeStyle = strong ? "#ff9800" : "rgba(255,152,0,.45)";
      ctx.lineWidth = strong ? 2 : 1;
      ctx.setLineDash([6, 4]);
      ctx.strokeRect(b[0] * SCALE + 0.5, b[1] * SCALE + 0.5, b[2] * SCALE, b[3] * SCALE);
      ctx.setLineDash([]);
    };
    const l = this.layer;
    if (l && l.type === "text" && this.boxes[l.id]) drawBox(this.boxes[l.id], true);
    if (this.tool === "move") for (const [id, b] of Object.entries(this.boxes)) if (!l || id !== l.id) drawBox(b, false);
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
