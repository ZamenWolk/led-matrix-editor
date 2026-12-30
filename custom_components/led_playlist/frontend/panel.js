// The editor panel: its state, and the frame and layer operations.
import { WS, SCALE, SIDE_BY_SIDE, uid, esc, clamp, copyName, MIN_REPEAT, playOrder, loadImage, eachLimit, PARALLEL_RENDERS, errText, MAX_REPEAT } from "./util.js";
import { paintDisplay } from "./display.js";
import { PANEL_HTML } from "./template.js";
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
    this._palette = [];
    this._palPath = null;
    this._showRoles = false;
    this.renders = new Map(); // frame id -> last server render {stamp, png, boxes, errors, resolved}, shown until a newer one is in
    this.palettes = new Map(); // image path -> its colours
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
    $("frames").addEventListener("click", (e) => { const f = e.target.closest("[data-i]"); if (f) this.selectFrame(Number(f.dataset.i), false, e.shiftKey); });
    this._bindDrag();
    bindCanvas(this);
    this._bindProps();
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
    if (l) { this.layerId = l.id; this.renderLayers(); this.renderLayerProps(); return l; }
    if (!create) return null;
    return this._addLayer("pixels", true);
  }

  /* --------------------------------------------------------------- repeat groups */
  groups() { return (this.playlist.groups ||= []); }
  // Groups as frame index spans [{a, b, times, g}], in playlist order. Invalid ones are not returned.
  spans() {
    const pos = new Map(this.playlist.frames.map((f, i) => [f.id, i]));
    const spans = [];
    for (const g of this.groups()) {
      const a = pos.get(g.first), b = pos.get(g.last);
      if (a === undefined || b === undefined || a > b || !(g.times >= MIN_REPEAT)) continue;
      spans.push({ a, b, times: Math.min(MAX_REPEAT, Math.round(g.times)), g });
    }
    spans.sort((x, y) => x.a - y.a);
    const kept = [];
    for (const s of spans) if (!kept.length || s.a > kept[kept.length - 1].b) kept.push(s); // an overlapping group is dropped
    return kept;
  }
  _spanAt(i) { return this.spans().find((s) => i >= s.a && i <= s.b); }
  // Drop the groups that stopped making sense (a frame was deleted or moved out of order, or two overlap).
  fixGroups() { this.playlist.groups = this.spans().map((s) => s.g); }
  _makeGroup(a, b, times) {
    if (!(a >= 0 && b < this.playlist.frames.length && a <= b)) { this.status("Pick an existing range of frames", "err"); return; }
    if (this.spans().some((s) => a <= s.b && b >= s.a)) { this.status("Those frames are already in a repeat group", "err"); return; }
    this.pushUndo();
    const fr = this.playlist.frames;
    this.groups().push({ first: fr[a].id, last: fr[b].id, times: clamp(Math.round(times) || MIN_REPEAT, MIN_REPEAT, MAX_REPEAT) });
    this.fixGroups();
    this.rangeFrom = null;
    this.setDirty(true);
    this._renderFrames(); this._renderFrameProps();
  }
  _ungroup(g) {
    this.pushUndo();
    this.playlist.groups = this.groups().filter((x) => x !== g);
    this.setDirty(true);
    this._renderFrames(); this._renderFrameProps();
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
    this._renderFrames(); this._renderFrameProps(); this.renderLayers(); this.renderLayerProps();
    this._applyZoom(); this.paint(); this.requestRender(true);
  }
  _blankFrame(name) {
    const c = document.createElement("canvas"); c.width = this.w; c.height = this.h;
    return { id: uid(), name, duration_ms: 3000, background: "#000000", layers: [{ id: uid(), type: "pixels", name: "Pixels", visible: true, png: c.toDataURL("image/png") }] };
  }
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
    const gone = this.frame.id, fr = this.playlist.frames;
    for (const g of this.groups()) { // a group follows its remaining frames; one without any disappears
      if (g.first === gone && g.last === gone) g.times = 0;
      else if (g.first === gone) g.first = fr[this.frameIdx + 1].id;
      else if (g.last === gone) g.last = fr[this.frameIdx - 1].id;
    }
    this.playlist.frames.splice(this.frameIdx, 1);
    this.fixGroups();
    this.setDirty(true);
    this.selectFrame(Math.min(this.frameIdx, this.playlist.frames.length - 1));
  }
  _moveFrame(from, to) {
    const n = this.playlist.frames.length;
    if (from === to || to < 0 || to >= n) return;
    this.pushUndo();
    const [f] = this.playlist.frames.splice(from, 1);
    this.playlist.frames.splice(to, 0, f);
    this.fixGroups();
    this.frameIdx = to;
    this.setDirty(true);
    this._renderFrames(); this._renderFrameProps();
  }
  _renderFrames() {
    const fr = this.playlist.frames;
    const spans = this.spans();
    const lo = this.rangeFrom == null ? -1 : Math.min(this.rangeFrom, this.frameIdx), hi = this.rangeFrom == null ? -1 : Math.max(this.rangeFrom, this.frameIdx);
    this.$("frames").innerHTML = fr.map((f, i) => {
      const g = spans.find((s) => i >= s.a && i <= s.b);
      const cls = [i === this.frameIdx ? "sel" : "", i >= lo && i <= hi && lo !== hi ? "inrange" : "", g ? "ingroup" : "", g && i === g.a ? "gfirst" : "", g && i === g.b ? "glast" : ""].join(" ");
      const tag = g && i === g.b ? `<span class="rep" title="This group of frames plays ${g.times} times in a row">:| &times;${g.times}</span>` : g && i === g.a ? `<span class="rep" title="Start of a repeat group">|:</span>` : "";
      return `
      <div class="frame ${cls}" data-i="${i}" draggable="true">
        <img ${this.renders.has(f.id) ? `src="${this.renders.get(f.id).png}"` : ""} alt="">${tag}
        <div class="cap"><span>${i + 1}. ${esc(f.name)}</span><span>${(f.duration_ms / 1000).toFixed(f.duration_ms % 1000 ? 2 : 0)}s</span></div>
      </div>`;
    }).join("");
    const total = playOrder(fr.length, spans).reduce((a, i) => a + fr[i].duration_ms, 0);
    this.$("loopInfo").textContent = `${fr.length} frame(s)${spans.length ? `, ${spans.length} repeat group(s)` : ""}, loop ${(total / 1000).toFixed(1)} s`;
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
        this._showThumb(f);
      });
    } catch (_) { /* the preview reports errors, a missing thumbnail is enough here */ }
  }
  _showThumb(frame) {
    const img = this.shadowRoot.querySelector(`.frame[data-i="${this.playlist.frames.indexOf(frame)}"] img`);
    if (img) img.src = this.renders.get(frame.id).png;
  }

  /* ----------------------------------------------------------- properties */
  _renderFrameProps() {
    const f = this.frame;
    if (!f) return;
    this.$("frameProps").innerHTML = `
      <h4>Frame</h4>
      <div class="row">
        <label style="flex:2">Name<input type="text" data-scope="frame" data-k="name" value="${esc(f.name)}"></label>
        <label>Time (s)<input type="number" min="0.04" max="3600" step="0.05" data-scope="frame" data-k="duration_s" value="${f.duration_ms / 1000}"></label>
      </div>
      <div class="row">
        <label class="inline">Background <input type="color" data-scope="frame" data-k="background" value="${f.background}"></label>
        <button data-act="allDur" title="Use this display time for every frame">Time to all</button>
      </div>
      ${this._groupProps()}`;
  }
  _groupProps() {
    const n = this.playlist.frames.length, g = this._spanAt(this.frameIdx);
    if (g) {
      return `<h4>Repeat group</h4>
      <div class="row">
        <span class="hint" style="flex:2">Frames ${g.a + 1} to ${g.b + 1} play in a row, then the playlist goes on.</span>
        <label>Times<input type="number" min="${MIN_REPEAT}" max="${MAX_REPEAT}" step="1" data-scope="group" data-k="times" value="${g.times}"></label>
        <button data-act="ungroup" title="Play these frames once again">Ungroup</button>
      </div>`;
    }
    const a = this.rangeFrom == null ? this.frameIdx : Math.min(this.rangeFrom, this.frameIdx);
    const b = this.rangeFrom == null ? Math.min(this.frameIdx + 1, n - 1) : Math.max(this.rangeFrom, this.frameIdx);
    return `<h4>Repeat group</h4>
      <div class="row">
        <label>From<input type="number" id="grpFrom" min="1" max="${n}" step="1" value="${a + 1}"></label>
        <label>To<input type="number" id="grpTo" min="1" max="${n}" step="1" value="${b + 1}"></label>
        <label>Times<input type="number" id="grpTimes" min="${MIN_REPEAT}" max="${MAX_REPEAT}" step="1" value="2"></label>
        <button data-act="group" title="Play frames From to To in a row, Times times, then go on (like a repeat sign on a music sheet). Shift-click frames to pick the range.">Group</button>
      </div>`;
  }
  renderLayers() {
    const f = this.frame;
    if (!f) return;
    const rows = [...f.layers].reverse().map((l) => `
      <div class="layer ${l.id === this.layerId ? "sel" : ""} ${l.visible ? "" : "hidden"}" data-id="${l.id}">
        <button data-act="vis" title="Show / hide">${l.visible ? "&#128065;" : "&ndash;"}</button>
        <span class="nm">${{ text: "T ", image: "&#9654; ", icon: "&#9733; ", pixels: "&#9638; " }[l.type] || ""}${esc(l.name)}</span>
        <button data-act="up" title="Move up">&uarr;</button><button data-act="down" title="Move down">&darr;</button>
        <button data-act="dup" title="Duplicate">&#10064;</button><button data-act="del" title="Delete">&times;</button>
      </div>`);
    this.$("layerList").innerHTML = rows.join("") || `<div class="hint">No layers: add one below.</div>`;
  }
  renderLayerProps() {
    this._palPath = null;
    const l = this.layer;
    const box = this.$("layerProps");
    if (!l) { box.innerHTML = `<div class="hint">Select a layer.</div>`; return; }
    if (l.type === "pixels") {
      box.innerHTML = `<h4>Pixel layer</h4>
        <label class="hint">Name<input type="text" data-scope="layer" data-k="name" value="${esc(l.name)}" style="width:100%"></label>
        <div class="row"><button data-act="clearLayer">Clear layer</button></div>
        <div class="hint">Paint with Pencil / Eraser / Fill. Transparent pixels show what is underneath.</div>`;
      return;
    }
    if (l.type === "image") { this._renderImageProps(l); return; }
    if (l.type === "icon") { this._renderIconProps(l); return; }
    const fonts = this._fontOptions(l.font);
    const num = (k, label, min, max) => `<label>${label}<input type="number" data-scope="layer" data-k="${k}" min="${min}" max="${max}" value="${l[k]}"></label>`;
    const opt = (k, v, t) => `<option value="${v}" ${l[k] === v ? "selected" : ""}>${t}</option>`;
    box.innerHTML = `<h4>Text layer</h4>
      <label class="hint">Name<input type="text" data-scope="layer" data-k="name" value="${esc(l.name)}" style="width:100%"></label>
      <label class="hint">Text (Home Assistant template, evaluated when you publish)<textarea id="txt" data-scope="layer" data-k="text" spellcheck="false">${esc(l.text)}</textarea></label>
      <div class="row"><input type="text" id="entPick" list="ents" placeholder="entity_id" style="flex:1"><button data-act="insEnt">Insert state</button></div>
      <div class="chips">
        <button data-snip="{{ now().strftime('%H:%M') }}">time</button>
        <button data-snip="{{ now().strftime('%d/%m') }}">date</button>
        <button data-snip="{{ states('sensor.x') | round(1) }}">round</button>
        <button data-snip="{{ state_attr('weather.home','temperature') }}">attr</button>
        <button data-snip="{% if is_state('x.y','on') %}ON{% else %}OFF{% endif %}">if</button>
      </div>
      <div class="row" style="align-items:center">
        <input type="color" id="tagColor" value="#ff0000" title="Colour for the selected text">
        <button data-act="tagColor" title="Wrap the selected text in a colour tag, [c=#rrggbb]...[/c]">Colour selection</button>
        <span class="hint" style="flex:1">Write <code>[c=#f00]red[/c]</code> to colour part of the text. A tag can hold a template, e.g. <code>[c={{ '#f00' if is_state('x.y','on') else '#0f0' }}]</code>. Type <code>[[c=</code> to show a tag as text.</span>
      </div>
      <div id="tplout" class="hint"></div>
      <div class="row">
        <label style="flex:2">Font<select data-scope="layer" data-k="font">${fonts}</select></label>
        ${num("size", "Size (px)", 3, 256)}
        <label class="inline"><input type="color" data-scope="layer" data-k="color" value="${l.color}"></label>
      </div>
      <div class="row">
        <label>Align<select data-scope="layer" data-k="align">${opt("align", "left", "Left")}${opt("align", "center", "Center")}${opt("align", "right", "Right")}</select></label>
        <label>Vertical<select data-scope="layer" data-k="valign">${opt("valign", "top", "Top")}${opt("valign", "middle", "Middle")}${opt("valign", "bottom", "Bottom")}</select></label>
      </div>
      <div class="row">
        <label class="inline"><input type="checkbox" data-scope="layer" data-k="antialias" ${l.antialias ? "checked" : ""}> Anti-aliased</label>
        <label class="inline"><input type="checkbox" data-scope="layer" data-k="wrap" ${l.wrap ? "checked" : ""}> Wrap</label>
      </div>
      <div class="row">${num("x", "X", -2048, 2048)}${num("y", "Y", -2048, 2048)}${num("w", "Box W", 1, 4096)}${num("h", "Box H (0=auto)", 0, 4096)}</div>
      <div class="row">${num("line_spacing", "Line spacing", -20, 100)}
        <label style="flex:2" title="Shown instead when the template fails or gives unavailable / unknown">Fallback<input type="text" data-scope="layer" data-k="fallback" value="${esc(l.fallback ?? "--")}"></label></div>`;
    this._fillEntityList();
    this._updateLayerFeedback();
  }
  _fontOptions(current) {
    const groups = {};
    for (const f of this.fonts) (groups[f.source] ||= []).push(f);
    let html = `<option value="" ${current === "" ? "selected" : ""}>Built-in (default)</option>`;
    for (const [src, list] of Object.entries(groups)) {
      html += `<optgroup label="${esc(src === "google" ? "Google Fonts" : src === "fonts" ? "Local (config/led_playlist/fonts)" : "Extra directory")}">`;
      html += list.map((f) => `<option value="${esc(f.id)}" ${current === f.id ? "selected" : ""}>${esc(f.family)} ${esc(f.style)}</option>`).join("");
      html += `</optgroup>`;
    }
    if (current && !this.fonts.some((f) => f.id === current)) html += `<option value="${esc(current)}" selected>(missing) ${esc(current)}</option>`;
    return html;
  }
  _fillEntityList() {
    const dl = this.$("ents");
    if (dl.childElementCount || !this._hass) return;
    dl.innerHTML = Object.keys(this._hass.states).sort().slice(0, 4000).map((e) => `<option value="${esc(e)}">`).join("");
  }
  _updateLayerFeedback() {
    const l = this.layer;
    const out = this.$("tplout");
    if (!out || !l) return;
    const warn = this.errors[l.id];
    const shown = this.resolved[l.id];
    if (l.type === "text") {
      out.className = warn ? "err" : "hint";
      out.textContent = (warn ? "Warning: " + warn + "\n" : "") + (shown !== undefined ? "Renders now as: " + shown + "  (frozen on the display when you publish)" : "");
    } else if (l.type === "icon") {
      out.className = warn ? "err" : "hint";
      out.textContent = (warn ? "Warning: " + warn + "\n" : "") + (shown !== undefined && !(warn && warn.includes("left out")) ? "Using icon: " + shown + "  (evaluated when you publish)" : "");
    } else if (l.type === "image") {
      out.className = warn ? "err" : "hint";
      const box = this.boxes[l.id];
      const sz = this.$("imgsize");
      if (sz) sz.textContent = box ? `Drawn at ${box[2]} x ${box[3]} px` : "";
      out.textContent = (warn ? "Warning: " + warn + "\n" : "") + (shown !== undefined && !(warn && warn.includes("left out")) ? "Using file: " + shown + "  (path is evaluated when you publish)" : "");
      this._refreshPalette();
    }
  }
  async _refreshPalette() {
    const l = this.layer;
    if (!l || l.type !== "image") return;
    const path = this.resolved[l.id] ?? l.path;
    if (!path || path === this._palPath) return;
    this._palPath = path;
    let palette = this.palettes.get(path);
    if (!palette) {
      try { palette = (await this.ws("image_palette", { entry_id: this.entryId, path })).palette; this.palettes.set(path, palette); } catch (_) { palette = []; }
    }
    if (path !== this._palPath) return; // another layer or file meanwhile
    this._palette = palette;
    this._renderRecolor();
  }
  _renderIconProps(l) {
    const num = (k, label, min, max) => `<label>${label}<input type="number" data-scope="layer" data-k="${k}" min="${min}" max="${max}" step="1" value="${l[k]}"></label>`;
    this.$("layerProps").innerHTML = `<h4>Icon layer</h4>
      <label class="hint">Name<input type="text" data-scope="layer" data-k="name" value="${esc(l.name)}" style="width:100%"></label>
      <label class="hint">Icon (<code>mdi:name</code>; template allowed)<input type="text" data-scope="layer" data-k="icon" value="${esc(l.icon)}" style="width:100%" placeholder="mdi:thermometer or {{ state_attr('sensor.x', 'icon') }}"></label>
      <label class="hint">Search Material Design Icons<input type="search" id="iconQ" placeholder="weather, thermometer, wifi..." style="width:100%" ${this.iconsAvailable ? "" : "disabled"}></label>
      <div id="iconRes" style="display:flex;flex-wrap:wrap;gap:4px;max-height:170px;overflow:auto">${this.iconsAvailable ? "" : `<span class="hint">Material icons are not available on this Home Assistant.</span>`}</div>
      <label class="hint" title="Used when the template fails or the icon does not exist">Fallback icon<input type="text" data-scope="layer" data-k="fallback" value="${esc(l.fallback)}" style="width:100%" placeholder="mdi:help-circle-outline"></label>
      <div id="tplout" class="hint"></div>
      <div class="row">${num("size", "Size (px)", 6, 256)}${num("x", "X", -2048, 2048)}${num("y", "Y", -2048, 2048)}
        <label>Colour<input type="color" data-scope="layer" data-k="color" value="${l.color}"></label></div>
      <label class="inline"><input type="checkbox" data-scope="layer" data-k="antialias" ${l.antialias ? "checked" : ""}> Anti-aliased</label>
      <div class="hint">One colour per icon. Thin strokes look better anti-aliased; untick it for hard-edged pixels. For a multi-colour picture use an image layer. An entity's own icon: <code>{{ state_attr('sensor.x', 'icon') }}</code>.</div>`;
    const q = this.$("iconQ");
    let timer = 0;
    const run = async () => {
      const res = this.$("iconRes");
      const text = q.value.trim();
      if (!text) { res.innerHTML = ""; return; }
      try {
        const r = await this.ws("icon_search", { entry_id: this.entryId, query: text });
        if (q.value.trim() !== text) return; // a newer query is already running
        res.innerHTML = r.icons.length
          ? r.icons.map((i) => `<button data-icon="${esc(i.name)}" title="${esc(i.name)}" style="padding:4px"><svg viewBox="0 0 24 24" width="26" height="26"><path d="${esc(i.path)}" fill="currentColor"></path></svg></button>`).join("")
          : `<span class="hint">No icon found.</span>`;
      } catch (e) { res.innerHTML = `<span class="hint">${esc(errText(e))}</span>`; }
    };
    q.oninput = () => { clearTimeout(timer); timer = setTimeout(run, 250); };
    this.$("iconRes").onclick = (e) => {
      const b = e.target.closest("[data-icon]");
      const lay = this.layer;
      if (!b || !lay || lay.type !== "icon") return;
      this.mutate(`pick:${lay.id}:icon`, () => { lay.icon = "mdi:" + b.dataset.icon; }, { immediate: true });
      this.shadowRoot.querySelector('#layerProps [data-k="icon"]').value = lay.icon;
      this.requestRender(true);
    };
    this._updateLayerFeedback();
  }
  _renderImageProps(l) {
    const num = (k, label, min, max, step = 1) => `<label>${label}<input type="number" data-scope="layer" data-k="${k}" min="${min}" max="${max}" step="${step}" value="${l[k]}"></label>`;
    const sizeRow = {
      scale: num("scale", "Scale (x)", 0.05, 16, 0.05),
      width: num("w", "Width (px)", 1, 1024) + `<span class="hint">height follows</span>`,
      height: num("h", "Height (px)", 1, 1024) + `<span class="hint">width follows</span>`,
      exact: num("w", "Width (px)", 1, 1024) + num("h", "Height (px)", 1, 1024),
    }[l.fit || "scale"];
    const options = (cur) => `<option value="">Choose a file…</option>` + this.images.map((i) => `<option value="${esc(i.id)}">${esc(i.id)} (${i.w}x${i.h})</option>`).join("");
    this.$("layerProps").innerHTML = `<h4>Image layer</h4>
      <label class="hint">Name<input type="text" data-scope="layer" data-k="name" value="${esc(l.name)}" style="width:100%"></label>
      <label class="hint">File (relative to the images folder; template allowed)<input type="text" data-scope="layer" data-k="path" value="${esc(l.path)}" style="width:100%" placeholder="weather/{{ states('weather.home') }}.png"></label>
      <select data-pick="path">${options()}</select>
      <label class="hint" title="Used when the template fails or the file does not exist">Fallback file<input type="text" data-scope="layer" data-k="fallback" value="${esc(l.fallback)}" style="width:100%" placeholder="weather/unknown.png"></label>
      <select data-pick="fallback">${options()}</select>
      <div id="tplout" class="hint"></div>
      <div class="row">${num("x", "X", -2048, 2048)}${num("y", "Y", -2048, 2048)}${num("tolerance", "Tolerance", 0, 255)}</div>
      <h4>Size</h4>
      <div class="row">
        <label title="Exact size can stretch the image; the other modes keep its proportions">Fit<select data-scope="layer" data-k="fit">${[["scale", "Scale factor"], ["width", "Width (ratio kept)"], ["height", "Height (ratio kept)"], ["exact", "Exact size"]].map(([v, n]) => `<option value="${v}" ${(l.fit || "scale") === v ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <label title="Crisp copies pixels (best for pixel art, uneven at non-integer sizes). Smooth blends colours (best for shrinking logos and photos).">Resize<select data-scope="layer" data-k="resize">${[["crisp", "Crisp (sharp pixels)"], ["smooth", "Smooth (blend)"]].map(([v, n]) => `<option value="${v}" ${(l.resize || "crisp") === v ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      </div>
      <div class="row" style="align-items:flex-end">${sizeRow}</div>
      <div id="imgsize" class="hint"></div>
      <h4>Colours</h4>
      <div class="hint">Each colour of the image can be replaced. Pixels within the tolerance of a colour follow it.</div>
      <div id="recolor" style="display:flex;flex-direction:column;gap:5px"></div>
      <div class="row"><button data-act="toggleRoles">${this._showRoles ? "Hide" : "Show"} weather roles</button>
        <input type="color" id="addSrcColor" value="#ff0000" title="Source colour"><button data-act="addSrc">Add source colour</button></div>`;
    this._palette = this.palettes.get(this.resolved[l.id] ?? l.path) || [];
    this._renderRecolor();
    this._updateLayerFeedback();
  }
  _renderRecolor() {
    const box = this.$("recolor");
    const l = this.layer;
    if (!box || !l || l.type !== "image") return;
    const roleName = (hex) => Object.entries(this.roles).find(([, h]) => h === hex)?.[0];
    const keys = new Set([...(this._palette || []), ...Object.keys(l.recolor || {})]);
    if (this._showRoles) Object.values(this.roles).forEach((h) => keys.add(h));
    box.innerHTML = [...keys].map((src) => {
      const tgt = (l.recolor || {})[src] || src;
      const role = roleName(src);
      return `<div class="rc"><span class="sw" style="display:inline-block;background:${src}" title="${src}"></span>
        <span class="nm2">${role ? esc(role) + " " : ""}<span class="hint">${src}</span></span>
        <span>&rarr;</span><input type="color" data-src="${src}" value="${tgt}">
        <button data-act="resetSrc" data-src="${src}" title="Back to the original colour">&#8634;</button></div>`;
    }).join("") || `<div class="hint">No colours to list: the file is missing, or it is a photo with too many colours (Add source colour still works).</div>`;
  }
  _bindProps() {
    const props = this.$("props");
    props.addEventListener("input", (e) => {
      const t = e.target;
      if (t.dataset?.src) {
        const l = this.layer;
        if (!l || l.type !== "image") return;
        this.mutate(`recolor:${l.id}:${t.dataset.src}`, () => {
          l.recolor = l.recolor || {};
          if (t.value.toLowerCase() === t.dataset.src) delete l.recolor[t.dataset.src];
          else l.recolor[t.dataset.src] = t.value.toLowerCase();
        });
        return;
      }
      if (t.dataset?.pick) {
        const l = this.layer;
        if (!l || !t.value) return;
        const k = t.dataset.pick;
        const pic = this.images.find((i) => i.id === t.value);
        this.mutate(`pick:${l.id}:${k}`, () => {
          l[k] = t.value;
          // a picture bigger than the display (a photo): fit it inside instead of showing its top-left corner at full size
          if (k === "path" && l.type === "image" && pic && l.fit === "scale" && l.scale === 1 && (pic.w > this.w || pic.h > this.h)) {
            if (pic.w / pic.h > this.w / this.h) { l.fit = "width"; l.w = this.w; } else { l.fit = "height"; l.h = this.h; }
            l.resize = "smooth";
          }
        }, { immediate: true });
        const inp = this.shadowRoot.querySelector(`#layerProps [data-k="${k}"]`);
        if (inp) inp.value = t.value;
        t.value = "";
        if (k === "path" && l.type === "image") this._renderImageProps(l);
        return;
      }
      const scope = t.dataset?.scope;
      if (!scope) return;
      if (scope === "group") {
        const g = this._spanAt(this.frameIdx)?.g;
        if (!g || Number.isNaN(t.valueAsNumber)) return;
        this.mutate(`group:${g.first}:times`, () => { g.times = clamp(Math.round(t.valueAsNumber), MIN_REPEAT, MAX_REPEAT); });
        this._renderFrames();
        return;
      }
      const obj = scope === "frame" ? this.frame : this.layer;
      if (!obj) return;
      let k = t.dataset.k;
      let v = t.type === "checkbox" ? t.checked : t.type === "number" ? t.valueAsNumber : t.value;
      if (t.type === "number" && Number.isNaN(v)) return;
      if (k === "duration_s") { k = "duration_ms"; v = Math.max(40, Math.round(v * 1000)); }
      this.mutate(`${scope}:${obj.id}:${k}`, () => { obj[k] = v; });
      if (k === "name" || k === "duration_ms") { this._renderFrames(); this.renderLayers(); }
      if (obj.type === "image" && k === "fit") {
        const b = this.boxes[obj.id];
        if (b && v !== "scale") this.mutate(`${scope}:${obj.id}:size`, () => { obj.w = Math.max(1, Math.min(1024, b[2])); obj.h = Math.max(1, Math.min(1024, b[3])); });
        this._renderImageProps(obj);
      }
      if (k === "background" || k === "font" || k === "path" || k === "icon" || k === "fallback" || k === "fit" || k === "resize") this.requestRender(true);
    });
    props.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      if (b.dataset.snip) return this._insertText(b.dataset.snip);
      const row = e.target.closest(".layer");
      if (row) return this._layerAction(row.dataset.id, b.dataset.act, true) ;
      switch (b.dataset.act) {
        case "allDur": this.mutate("alldur", () => this.playlist.frames.forEach((f) => (f.duration_ms = this.frame.duration_ms))); this._renderFrames(); break;
        case "group": this._makeGroup(Number(this.$("grpFrom").value) - 1, Number(this.$("grpTo").value) - 1, Number(this.$("grpTimes").value)); break;
        case "ungroup": { const g = this._spanAt(this.frameIdx)?.g; if (g) this._ungroup(g); break; }
        case "clearLayer": this._clearLayer(); break;
        case "toggleRoles": this._showRoles = !this._showRoles; this.renderLayerProps(); break;
        case "resetSrc": { const l = this.layer; if (l?.recolor && b.dataset.src in l.recolor) { this.mutate(`recolor:${l.id}:${b.dataset.src}`, () => { delete l.recolor[b.dataset.src]; }); this._renderRecolor(); } break; }
        case "addSrc": { const l = this.layer; const v = this.$("addSrcColor").value.toLowerCase(); if (l?.type === "image") { this._palette = [...new Set([...(this._palette || []), v])]; this._renderRecolor(); } break; }
        case "tagColor": this._tagSelection(this.$("tagColor").value); break;
        case "insEnt": { const v = this.$("entPick").value.trim(); if (v) this._insertText(`{{ states('${v}') }}`); break; }
      }
    });
    props.addEventListener("click", (e) => {
      const row = e.target.closest(".layer");
      if (row && !e.target.closest("button")) { this.layerId = row.dataset.id; this.renderLayers(); this.renderLayerProps(); this.paint(); }
    });
  }
  /** Wrap the selected text of the text box in a colour tag (no selection: insert an empty pair and sit inside it). */
  _tagSelection(colour) {
    const ta = this.$("txt");
    const l = this.layer;
    if (!ta || !l) return;
    const a = ta.selectionStart ?? ta.value.length, b = ta.selectionEnd ?? a;
    const open = `[c=${colour}]`, close = "[/c]";
    ta.value = ta.value.slice(0, a) + open + ta.value.slice(a, b) + close + ta.value.slice(b);
    ta.focus();
    ta.selectionStart = a + open.length;
    ta.selectionEnd = b + open.length;
    this.mutate(`layer:${l.id}:text`, () => { l.text = ta.value; });
  }
  _insertText(s) {
    const ta = this.$("txt");
    const l = this.layer;
    if (!ta || !l) return;
    const a = ta.selectionStart ?? ta.value.length, b = ta.selectionEnd ?? a;
    ta.value = ta.value.slice(0, a) + s + ta.value.slice(b);
    ta.focus(); ta.selectionStart = ta.selectionEnd = a + s.length;
    this.mutate(`layer:${l.id}:text`, () => { l.text = ta.value; });
  }

  /* --------------------------------------------------------------- layers */
  _addLayer(type, silent = false) {
    if (!silent) this.pushUndo();
    const l = type === "icon"
      ? { id: uid(), type, name: "Icon", visible: true, icon: "mdi:weather-sunny", fallback: "mdi:help-circle-outline", size: 16, color: "#ffffff", x: 0, y: 0, antialias: true }
      : type === "image"
      ? { id: uid(), type, name: "Image", visible: true, path: "weather/sunny.png", fallback: "", x: 0, y: 0, fit: "scale", scale: 1, w: 32, h: 32, resize: "crisp", tolerance: 40, recolor: {} }
      : type === "pixels"
      ? (() => { const c = document.createElement("canvas"); c.width = this.w; c.height = this.h; return { id: uid(), type, name: "Pixels", visible: true, png: c.toDataURL("image/png") }; })()
      : { id: uid(), type, name: "Text", visible: true, text: "Hello", font: "", size: 12, color: "#ffffff", x: 0, y: 0, w: this.w, h: 0, align: "left", valign: "top", antialias: false, wrap: true, line_spacing: 0, fallback: "--" };
    this.frame.layers.push(l);
    this.layerId = l.id;
    if (type === "pixels") { const c = document.createElement("canvas"); c.width = this.w; c.height = this.h; this.pix.set(l.id, c); c.getContext("2d", { willReadFrequently: true }); }
    this.setDirty(true);
    this.renderLayers(); this.renderLayerProps(); this.requestRender(true);
    return l;
  }
  _layerAction(id, act, fromRow) {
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
    this.renderLayers(); this.renderLayerProps(); this.requestRender(true);
  }
  _clearLayer() {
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
      this._showThumb(frame);
      this.paint();
      this._updateLayerFeedback();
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

  syncXY(l) {
    for (const k of ["x", "y"]) { const i = this.shadowRoot.querySelector(`#layerProps [data-k="${k}"]`); if (i) i.value = l[k]; }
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
