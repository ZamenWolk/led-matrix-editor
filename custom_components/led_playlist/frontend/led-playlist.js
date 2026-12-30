/* LED Playlist: editor panel (<led-playlist-panel>) + Lovelace card (<led-playlist-card>).
 * Vanilla web components, no build step. Talks to the integration over the HA websocket
 * (hass.connection.sendMessagePromise), so it inherits HA auth. */

const WS = "led_playlist/";
const SCALE = 8; // internal canvas pixels per LED
const SIDE_BY_SIDE = "(max-width:900px) and (max-height:500px) and (orientation:landscape)"; // same query as in the CSS
const uid = () => Math.random().toString(36).slice(2, 14);
const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
// Name of a duplicate: "X copy", then "X copy 2", "X copy 3"..., also when duplicating a copy.
function copyName(name, taken) {
  const base = (name.replace(/( copy( \d+)?)+$/i, "") || name).slice(0, 50);
  let out = `${base} copy`;
  for (let n = 2; taken.includes(out); n++) out = `${base} copy ${n}`;
  return out;
}
// Repeat groups ("repeat signs"): consecutive frames played `times` in a row (2..255), then playback goes on.
// Wire flags (see encoding.py): bit 0 = frame starts a group, bit 1 = ends it, high byte = repeat count on the end frame.
const MIN_REPEAT = 2, MAX_REPEAT = 255;
function spansFromFlags(frames) {
  const spans = []; let a = null;
  frames.forEach((f, i) => {
    const w = f.flags || 0;
    if (w & 1) a = i;
    if ((w & 2) && a !== null) { spans.push({ a, b: i, times: w >> 8 }); a = null; }
  });
  return spans;
}
// Frame indices in the order one pass of the playlist shows them. spans: [{a, b, times}], sorted, no overlap.
function playOrder(n, spans) {
  const order = []; let i = 0;
  for (const g of spans) {
    while (i < g.a) order.push(i++);
    for (let k = 0; k < g.times; k++) for (let j = g.a; j <= g.b; j++) order.push(j);
    i = g.b + 1;
  }
  while (i < n) order.push(i++);
  return order;
}
const hex2rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
const rgb2hex = (r, g, b) => "#" + [r, g, b].map((v) => v.toString(16).padStart(2, "0")).join("");
const loadImage = (src) =>
  new Promise((res, rej) => {
    const im = new Image();
    im.onload = () => res(im);
    im.onerror = () => rej(new Error("image decode failed"));
    im.src = src;
  });
// Run `fn` over `items`, `n` at a time: a few renders in flight hide the round trip of a remote Home Assistant.
const eachLimit = async (items, n, fn) => {
  let next = 0;
  await Promise.all(Array.from({ length: Math.min(n, items.length) }, async () => { while (next < items.length) { const i = next++; await fn(items[i], i); } }));
};
const PARALLEL_RENDERS = 4;
const errText = (e) => (e && (e.message || e.error?.message || e.code)) || String(e);

/** Paint `src` (a w*h canvas) onto `canvas`, as plain pixels or as round LEDs. */
function paintDisplay(canvas, src, w, h, { led = true, grid = false, scale = SCALE } = {}) {
  const S = scale;
  if (canvas.width !== w * S) canvas.width = w * S;
  if (canvas.height !== h * S) canvas.height = h * S;
  const ctx = canvas.getContext("2d");
  if (!led) {
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(src, 0, 0, w * S, h * S);
    if (grid) {
      ctx.strokeStyle = "rgba(128,128,128,.35)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = 1; x < w; x++) { ctx.moveTo(x * S + 0.5, 0); ctx.lineTo(x * S + 0.5, h * S); }
      for (let y = 1; y < h; y++) { ctx.moveTo(0, y * S + 0.5); ctx.lineTo(w * S, y * S + 0.5); }
      ctx.stroke();
    }
    return;
  }
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  const d = src.getContext("2d").getImageData(0, 0, w, h).data;
  const r = S * 0.43;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * 4;
      const off = d[i] + d[i + 1] + d[i + 2] < 12;
      ctx.fillStyle = off ? "#141414" : `rgb(${d[i]},${d[i + 1]},${d[i + 2]})`;
      ctx.beginPath();
      ctx.arc((x + 0.5) * S, (y + 0.5) * S, r, 0, 6.2832);
      ctx.fill();
    }
  }
}

const SHARED_CSS = `
  :host { display:block; color:var(--primary-text-color); font-family:var(--paper-font-body1_-_font-family, Roboto, sans-serif); }
  * { box-sizing:border-box; }
  button, select, input, textarea { font:inherit; color:inherit; }
  button { background:var(--secondary-background-color, #eee); border:1px solid var(--divider-color,#ccc); border-radius:6px; padding:5px 10px; cursor:pointer; }
  button:hover { border-color:var(--primary-color); }
  button:disabled { opacity:.45; cursor:default; }
  button.primary { background:var(--primary-color); color:var(--text-primary-color,#fff); border-color:var(--primary-color); }
  button.active { background:var(--primary-color); color:var(--text-primary-color,#fff); border-color:var(--primary-color); }
  input[type=text], input[type=number], select, textarea { background:var(--card-background-color,#fff); border:1px solid var(--divider-color,#ccc); border-radius:6px; padding:5px 7px; min-width:0; }
  canvas { image-rendering:pixelated; }
`;

/* ============================================================== Panel */
// Home Assistant destroys the panel when you open another page, without the browser leaving: unsaved work is kept
// here (display id -> editor state) and picked up by the next panel.
const drafts = new Map();
window.addEventListener("beforeunload", (e) => { if (drafts.size) { e.preventDefault(); e.returnValue = ""; } });

class LedPlaylistPanel extends HTMLElement {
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
    this._onKey ||= (e) => { if (this._built) this._key(e); };
    this._onUnload ||= (e) => { if (this.dirty) { e.preventDefault(); e.returnValue = ""; } };
    window.addEventListener("keydown", this._onKey);
    window.addEventListener("beforeunload", this._onUnload);
  }
  disconnectedCallback() {
    // a panel that left the page must not keep reacting to Ctrl+S or Ctrl+Z
    window.removeEventListener("keydown", this._onKey);
    window.removeEventListener("beforeunload", this._onUnload);
    if (!this.dirty || !this.playlistId) return;
    this._syncPixels();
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

  _ws(type, payload = {}) {
    return this._hass.connection.sendMessagePromise({ type: WS + type, ...payload });
  }

  /* ----------------------------------------------------------- bootstrap */
  async _init() {
    this._build();
    try {
      this.entries = await this._ws("list");
    } catch (e) {
      this._status("Cannot reach the LED Playlist integration: " + errText(e), "err");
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
    await this._loadEntry(id);
  }

  async _loadEntry(id, playlistId) {
    this.entryId = id;
    localStorage.setItem("led_playlist_entry", id);
    const draft = drafts.get(id);
    const want = playlistId || draft?.playlistId || localStorage.getItem("led_playlist_pl_" + id);
    let res;
    try {
      res = await this._ws("get", { entry_id: id, ...(want ? { playlist_id: want } : {}) });
    } catch (e) {
      if (!want) throw e;
      res = await this._ws("get", { entry_id: id }); // remembered playlist was deleted
    }
    this.playlists = res.playlists || [];
    this.playlistId = res.playlist_id;
    localStorage.setItem("led_playlist_pl_" + id, this.playlistId);
    this._renderPlaylistSelect();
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
    this._setDirty(false);
    this._showStatus(res.status);
    drafts.delete(id);
    if (draft && draft.playlistId === this.playlistId) {
      const { playlist, frameIdx, layerId, undoStack, redoStack } = draft;
      Object.assign(this, { playlist, frameIdx, layerId, undoStack, redoStack });
      this._setDirty(true);
      this._status("Your unsaved changes are back. Save to keep them, or reload the page to drop them.", "ok");
    }
    await this._selectFrame(this.frameIdx, true);
    this._ensureThumbs();
  }

  /* --------------------------------------------------------------- DOM */
  _build() {
    if (this._built) return;
    this._built = true;
    this.shadowRoot.innerHTML = `
    <style>
      ${SHARED_CSS}
      :host { height:100%; background:var(--primary-background-color); }
      .app { display:flex; flex-direction:column; height:100vh; max-height:100%; }
      header { display:flex; align-items:center; gap:8px; padding:6px 12px; background:var(--app-header-background-color, var(--card-background-color)); border-bottom:1px solid var(--divider-color); flex-wrap:wrap; }
      header .title { font-size:20px; font-weight:500; margin-right:8px; }
      .grow { flex:1; }
      #status { font-size:13px; color:var(--secondary-text-color); max-width:34vw; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
      #status.err { color:var(--error-color,#c00); } #status.ok { color:var(--success-color,#2a8f2a); }
      main { flex:1; display:grid; grid-template-columns:178px minmax(0,1fr) 330px; min-height:0; }
      aside { overflow:auto; padding:8px; }
      #framesCol { border-right:1px solid var(--divider-color); display:flex; flex-direction:column; gap:6px; }
      #props { border-left:1px solid var(--divider-color); }
      .frame { border:2px solid transparent; border-radius:8px; padding:4px; cursor:pointer; background:var(--card-background-color); }
      .frame.sel { border-color:var(--primary-color); }
      .frame { position:relative; }
      .frame.inrange { background:color-mix(in srgb, var(--primary-color) 18%, var(--card-background-color)); }
      .frame.ingroup { border-left:5px solid var(--accent-color,#f60); border-radius:2px 8px 8px 2px; }
      .frame.ingroup.gfirst { border-top-left-radius:8px; } .frame.ingroup.glast { border-bottom-left-radius:8px; }
      .frame .rep { position:absolute; top:8px; right:8px; background:var(--accent-color,#f60); color:#fff; font-size:12px; font-weight:600; border-radius:10px; padding:0 7px; line-height:18px; }
      .frame.dragover { border-top-color:var(--accent-color,#f60); }
      .frame img { width:100%; display:block; border-radius:4px; background:#000; aspect-ratio:2/1; image-rendering:pixelated; }
      .frame .cap { font-size:12px; color:var(--secondary-text-color); display:flex; justify-content:space-between; padding:2px 2px 0; }
      #stage { overflow:auto; padding:10px 14px; display:flex; flex-direction:column; gap:8px; align-items:flex-start; }
      .toolbar { display:flex; flex-wrap:wrap; gap:6px; align-items:center; }
      .toolbar .sep { width:1px; align-self:stretch; background:var(--divider-color); margin:0 4px; }
      #cvBox { width:100%; }
      #cv { background:#000; border-radius:6px; box-shadow:0 1px 6px rgba(0,0,0,.4); touch-action:none; cursor:crosshair; max-width:100%; }
      .narrow-only, .short { display:none; }
      /* "-" / "+" around number fields, for touch (added by _bindSteppers); invisible on a desktop, where the field has its own spinner */
      .stepper { display:contents; }
      .stepper .st { display:none; }
      .swatches { display:flex; flex-wrap:wrap; gap:3px; max-width:340px; }
      .sw { width:18px; height:18px; border:1px solid var(--divider-color); border-radius:3px; cursor:pointer; padding:0; }
      input[type=color] { width:36px; height:30px; padding:1px; border:1px solid var(--divider-color); border-radius:6px; background:none; }
      .sec { border-bottom:1px solid var(--divider-color); padding:8px 0 10px; display:flex; flex-direction:column; gap:7px; }
      .sec h4 { margin:0; font-size:13px; text-transform:uppercase; letter-spacing:.05em; color:var(--secondary-text-color); font-weight:500; }
      .row { display:flex; gap:6px; align-items:center; flex-wrap:wrap; }
      .row label { font-size:12px; color:var(--secondary-text-color); display:flex; flex-direction:column; gap:2px; flex:1; min-width:60px; }
      .row label.inline { flex-direction:row; align-items:center; gap:5px; flex:0 0 auto; }
      .row input[type=number] { width:100%; }
      textarea { width:100%; min-height:70px; font-family:monospace; font-size:13px; resize:vertical; }
      .layer { display:flex; align-items:center; gap:4px; padding:3px 5px; border:1px solid var(--divider-color); border-radius:6px; cursor:pointer; background:var(--card-background-color); }
      .layer.sel { border-color:var(--primary-color); box-shadow:inset 0 0 0 1px var(--primary-color); }
      .layer .nm { flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:13px; }
      .layer.hidden .nm { opacity:.45; text-decoration:line-through; }
      .layer button { padding:1px 6px; font-size:12px; }
      .hint { font-size:12px; color:var(--secondary-text-color); }
      #tplout { font-family:monospace; font-size:12px; padding:5px 7px; border-radius:6px; background:var(--secondary-background-color); white-space:pre-wrap; word-break:break-word; }
      #tplout.err { color:var(--error-color,#c00); }
      .rc { display:flex; align-items:center; gap:6px; font-size:13px; } .rc .nm2 { flex:1; } .rc input[type=color] { width:34px; height:26px; }
      .chips { display:flex; flex-wrap:wrap; gap:4px; } .chips button { font-size:11px; padding:2px 6px; font-family:monospace; }
      dialog { border:1px solid var(--divider-color); border-radius:12px; background:var(--card-background-color); color:var(--primary-text-color); width:min(560px,92vw); }
      dialog::backdrop { background:rgba(0,0,0,.45); }
      #playDlg { width:min(1060px,96vw); padding:12px; }
      #gifDlg { width:min(680px,96vw); }
      #gifCv { display:block; width:100%; aspect-ratio:2/1; background:#000; border-radius:6px; }
      #gifDlg input[type=range] { width:100%; }
      #playCv { display:block; width:100%; max-height:70vh; object-fit:contain; background:#000; border-radius:6px; }
      #playBar { width:100%; height:4px; margin:6px 0; background:var(--divider-color); } #playBar div { height:100%; width:0; background:var(--primary-color); }
      table { width:100%; border-collapse:collapse; font-size:13px; } td, th { text-align:left; padding:3px 6px; border-bottom:1px solid var(--divider-color); }
      /* Tablets and phones: one column. The preview stays pinned at the top while the rest scrolls underneath,
         so what you edit is always in view. */
      @media (max-width:900px) {
        main { display:flex; flex-direction:column; overflow:auto; overscroll-behavior:contain; }
        main > *, #stage > * { flex:none; }
        #stage { display:contents; }
        #cvBox { order:0; position:sticky; top:0; z-index:5; overflow:auto; max-height:46vh; padding:6px 8px; background:var(--primary-background-color); border-bottom:1px solid var(--divider-color); }
        #cv { border-radius:4px; }
        #tools { order:1; padding:8px 8px 2px; }
        #swatches { order:2; padding:4px 8px; max-width:none; }
        #coord { order:3; padding:0 8px; }
        #stage > .hint:last-child { display:none; }
        #framesCol { order:4; border:0; border-top:1px solid var(--divider-color); }
        #props { order:5; border:0; border-top:1px solid var(--divider-color); overflow:visible; }
        aside { overflow:visible; }
        .frames-list { flex-direction:row !important; overflow-x:auto; padding-bottom:4px; }
        .frame { min-width:130px; }
        .narrow-only { display:inline-block; }
        #tools label.row:first-of-type { flex:1 1 100% !important; }
        #tools #brush { flex:1; width:auto !important; }
        dialog { max-height:90vh; overflow:auto; }
      }
      @media (max-width:700px), (max-height:500px) {
        /* compact header: the selects share the width, undo / redo and publish get short labels */
        header { gap:6px; padding:6px 8px; }
        header .title, #status:empty, header .grow { display:none; }
        #display, #plsel { order:1; flex:1 1 calc(50% - 40px); min-width:0; }
        header > button { order:2; }
        #plBtn { margin-right:auto; }
        #status { order:3; flex:0 1 140px; }
        .wide { display:none; } .short { display:inline; }
      }
      @media (max-width:700px) {
        #status { flex:1 0 100%; max-width:none; } /* its own row under the buttons */
      }
      /* Phone held sideways: the preview and tools stay pinned on the left, frames and properties scroll on the right. */
      @media ${SIDE_BY_SIDE} {
        main { display:grid; grid-template-columns:minmax(0,1.15fr) minmax(0,1fr); grid-template-rows:auto 1fr; overflow:auto; align-items:start; }
        #stage { display:flex; grid-column:1; grid-row:1 / span 2; position:sticky; top:0; max-height:calc(100vh - var(--hdr, 100px)); overflow:auto; padding:0; gap:0; }
        #cvBox { order:-1; position:static; max-height:none; border-bottom:0; }
        #tools, #swatches, #coord { order:initial; }
        #framesCol { grid-column:2; grid-row:1; order:initial; border-top:0; }
        #props { grid-column:2; grid-row:2; order:initial; border-top:0; }
        .frames-list { flex-wrap:nowrap; }
      }
      /* Touch: bigger targets, and 16px text in fields so iOS does not zoom the page when one is focused. */
      @media (max-width:900px), (pointer:coarse) {
        button, select, input[type=text], input[type=number] { min-height:40px; }
        input, select, textarea { font-size:16px; }
        button { padding:6px 12px; }
        input[type=color] { width:44px; height:40px; }
        input[type=checkbox] { width:22px; height:22px; }
        input[type=range] { height:32px; }
        .sw { width:30px; height:30px; }
        .swatches { gap:6px; }
        .layer { padding:4px 6px; }
        .layer button { min-height:34px; min-width:36px; padding:2px 8px; font-size:14px; }
        .chips button { min-height:32px; font-size:13px; }
        .rc input[type=color] { width:44px; height:36px; }
        #cv { cursor:default; }
        .stepper { display:flex; align-items:stretch; width:100%; }
        .stepper input[type=number] { flex:1 1 auto; width:auto; min-width:0; text-align:center; border-radius:0; padding-left:2px; padding-right:2px; -moz-appearance:textfield; }
        .stepper input[type=number]::-webkit-inner-spin-button, .stepper input[type=number]::-webkit-outer-spin-button { -webkit-appearance:none; margin:0; }
        .stepper .st { display:flex; align-items:center; justify-content:center; flex:0 0 38px; border:1px solid var(--divider-color); background:var(--secondary-background-color,#eee); font-size:22px; line-height:1; user-select:none; -webkit-user-select:none; cursor:pointer; touch-action:none; }
        .stepper .st:first-child { border-radius:6px 0 0 6px; border-right:0; }
        .stepper .st:last-child { border-radius:0 6px 6px 0; border-left:0; }
        .stepper .st:active { background:var(--primary-color); color:var(--text-primary-color,#fff); }
        .row label.hasst { min-width:128px; }
      }
    </style>
    <div class="app">
      <header>
        <ha-menu-button></ha-menu-button>
        <div class="title">LED Playlist</div>
        <select id="display"></select>
        <select id="plsel" title="Playlist (the display holds one playlist at a time)"></select>
        <button id="plBtn" title="Create, rename, duplicate or delete playlists">Playlists…</button>
        <span class="grow"></span>
        <span id="status"></span>
        <button id="undo" title="Undo (Ctrl+Z)"><span class="wide">Undo</span><span class="short">&#8630;</span></button>
        <button id="redo" title="Redo (Ctrl+Y)"><span class="wide">Redo</span><span class="short">&#8631;</span></button>
        <button id="play" title="Play the playlist with its real timings, unsaved edits included">&#9654;<span class="wide"> Preview</span></button>
        <button id="save">Save</button>
        <button id="publish" class="primary" title="Save, render and send to the display over MQTT"><span class="wide">Save &amp; publish</span><span class="short">Publish</span></button>
      </header>
      <main>
        <aside id="framesCol">
          <div id="frames" class="frames-list" style="display:flex;flex-direction:column;gap:6px"></div>
          <div class="row">
            <button id="addFrame" title="Add a frame after this one">+ Frame</button>
            <button id="dupFrame" title="Duplicate frame">Copy</button>
            <button id="delFrame" title="Delete frame (undo with Ctrl+Z)">Del</button>
          </div>
          <div class="row"><button id="frameUp" title="Move earlier">&uarr;</button><button id="frameDown" title="Move later">&darr;</button></div>
          <div class="row"><button id="gifBtn" title="Make frames from an animated GIF">Import GIF…</button></div>
          <div id="loopInfo" class="hint"></div>
        </aside>
        <section id="stage">
          <div class="toolbar" id="tools">
            <button data-tool="pencil" title="Pencil (P)">Pencil</button>
            <button data-tool="eraser" title="Eraser (E)">Eraser</button>
            <button data-tool="fill" title="Fill region (F)">Fill</button>
            <button data-tool="picker" title="Pick colour (I)">Pick</button>
            <button data-tool="move" title="Select / move text layers (V, arrows nudge)">Move text</button>
            <button data-tool="pan" class="narrow-only" title="Scroll a zoomed preview with one finger">Pan</button>
            <span class="sep"></span>
            <label class="row" style="gap:4px;flex:0;flex-wrap:nowrap;white-space:nowrap;align-items:center">Brush <input type="range" id="brush" min="1" max="32" step="1" value="1" style="width:110px"><input type="number" id="brushNum" min="1" max="32" step="1" value="1" style="width:58px"></label>
            <input type="color" id="color" value="#ffffff" title="Paint colour">
            <label class="row" style="gap:4px;flex:0;white-space:nowrap" title="Fill: region = what you see (all layers) instead of the active layer's own pixels"><input type="checkbox" id="fillAll"> fill all layers</label>
            <span class="sep"></span>
            <button id="ledToggle" title="Round LED look vs flat pixels">LED look</button>
            <button id="gridToggle" title="Pixel grid (flat mode)">Grid</button>
            <select id="zoom" title="Preview size"><option value="fit">Fit</option><option value="512">x4</option><option value="768">x6</option><option value="1024">x8</option><option value="1280">x10</option></select>
          </div>
          <div class="swatches" id="swatches"></div>
          <div id="cvBox"><canvas id="cv"></canvas></div>
          <div class="hint" id="coord">&nbsp;</div>
          <div class="hint">Preview is rendered by the server and quantised to RGB565, exactly what is sent to the panel.</div>
        </section>
        <aside id="props">
          <div class="sec" id="frameProps"></div>
          <div class="sec"><h4>Layers (top first)</h4><div id="layerList" style="display:flex;flex-direction:column;gap:4px"></div>
            <div class="row"><button id="addPixels">+ Pixels</button><button id="addText">+ Text</button><button id="addImage">+ Image</button><button id="addIcon" title="Material Design Icon (single colour)">+ Icon</button><button id="fontsBtn">Fonts…</button><button id="imagesBtn">Images…</button></div></div>
          <div class="sec" id="layerProps"></div>
        </aside>
      </main>
      <dialog id="fontDlg"></dialog>
      <dialog id="imgDlg"></dialog>
      <dialog id="plDlg"></dialog>
      <dialog id="playDlg"></dialog>
      <dialog id="gifDlg"></dialog>
      <datalist id="ents"></datalist>
    </div>`;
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
      if (this.dirty && !(await this._save())) { e.target.value = this.entryId; return; } // never drop edits silently
      this._loadEntry(next).catch((er) => this._status(errText(er), "err"));
    });
    $("plsel").addEventListener("change", (e) => this._switchPlaylist(e.target.value));
    $("plBtn").onclick = () => this._openPlaylists();
    $("undo").onclick = () => this._undo();
    $("redo").onclick = () => this._redo();
    $("save").onclick = () => this._save();
    $("play").onclick = () => this._openPlayer();
    $("playDlg").addEventListener("close", () => this._closePlayer());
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
    $("imagesBtn").onclick = () => this._openImages();
    $("gifBtn").onclick = () => this._openGif();
    $("gifDlg").addEventListener("close", () => { clearTimeout(this._gifTimer); clearTimeout(this._gifAnim); this._gifSeq = (this._gifSeq || 0) + 1; });
    $("fontsBtn").onclick = () => this._openFonts();
    $("tools").addEventListener("click", (e) => { const t = e.target.closest("[data-tool]"); if (t) this._setTool(t.dataset.tool); });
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
    $("color").oninput = (e) => this._setColor(e.target.value, false);
    $("color").onchange = (e) => this._setColor(e.target.value, true);
    $("ledToggle").onclick = () => { this.led = !this.led; this._paint(); this._syncToolbar(); };
    $("gridToggle").onclick = () => { this.grid = !this.grid; if (this.grid) this.led = false; this._paint(); this._syncToolbar(); };
    this._bindSteppers();
    $("zoom").onchange = (e) => { this.zoom = e.target.value; this._applyZoom(); };
    for (const q of ["(max-width:900px)", SIDE_BY_SIDE]) window.matchMedia(q).addEventListener("change", () => this._applyZoom()); // rotate / resize
    $("swatches").addEventListener("click", (e) => { const s = e.target.closest("[data-c]"); if (s) this._setColor(s.dataset.c, true); });
    $("frames").addEventListener("click", (e) => { const f = e.target.closest("[data-i]"); if (f) this._selectFrame(Number(f.dataset.i), false, e.shiftKey); });
    this._bindDrag();
    this._bindCanvas();
    this._bindProps();
    this._syncToolbar();
    this._renderSwatches();
  }

  /* ------------------------------------------------------------- toolbar */
  /** "-" / "+" buttons around every number field of the panel, so a value can be tweaked without the keyboard
   *  (which also shifts the preview). Hold to repeat, faster the longer you hold. Shown on touch / narrow screens only. */
  _bindSteppers() {
    const root = this.shadowRoot;
    const enhance = () => {
      root.querySelectorAll("input[type=number]:not([data-st]):not([id])").forEach((inp) => {
        inp.dataset.st = "1";
        const wrap = document.createElement("span");
        wrap.className = "stepper";
        const btn = (dir) => {
          const b = document.createElement("span");
          b.className = "st"; b.dataset.dir = dir; b.setAttribute("role", "button");
          b.setAttribute("aria-label", dir < 0 ? "Decrease" : "Increase");
          b.textContent = dir < 0 ? "\u2212" : "+";
          return b;
        };
        inp.replaceWith(wrap);
        wrap.append(btn(-1), inp, btn(1));
        inp.closest("label")?.classList.add("hasst");
      });
    };
    new MutationObserver(enhance).observe(root.querySelector(".app"), { childList: true, subtree: true });
    enhance();
    const nudge = (inp, dir, mult) => {
      const step = parseFloat(inp.step) || 1;
      const decimals = (String(step).split(".")[1] || "").length;
      const min = inp.min !== "" ? Number(inp.min) : -Infinity, max = inp.max !== "" ? Number(inp.max) : Infinity;
      let v = Number.isNaN(inp.valueAsNumber) ? (Number.isFinite(min) ? min : 0) : inp.valueAsNumber;
      v = clamp(v + dir * step * mult, min, max);
      inp.value = v.toFixed(decimals);
      inp.dispatchEvent(new Event("input", { bubbles: true }));
    };
    let timer = null;
    const stop = () => { clearTimeout(timer); timer = null; };
    root.addEventListener("pointerdown", (e) => {
      const b = e.target.closest?.(".st");
      if (!b) return;
      e.preventDefault();
      const inp = b.parentElement.querySelector("input");
      const dir = Number(b.dataset.dir);
      let ticks = 0;
      stop();
      nudge(inp, dir, 1);
      const loop = () => { ticks++; nudge(inp, dir, ticks > 30 ? 20 : ticks > 12 ? 5 : 1); timer = setTimeout(loop, 90); };
      timer = setTimeout(loop, 400);
    });
    for (const t of ["pointerup", "pointercancel"]) window.addEventListener(t, stop);
    // a tap inside a <label> would otherwise focus its field, and open the keyboard
    root.addEventListener("click", (e) => { if (e.target.closest?.(".st")) e.preventDefault(); });
  }
  _setTool(t) {
    this.tool = t;
    // "pan" hands one-finger drags to the browser, so a zoomed preview can be scrolled; every other tool keeps them
    this.$("cv").style.touchAction = t === "pan" ? "pan-x pan-y" : "none";
    this._syncToolbar(); this._paint();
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
  _setColor(c, remember) {
    this.color = c.toLowerCase();
    this.$("color").value = this.color;
    if (remember && !this.recent.includes(this.color)) {
      this.recent.unshift(this.color);
      this.recent = this.recent.slice(0, 14);
      this._renderSwatches();
    }
    if (this.tool === "picker") this._setTool("pencil");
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
  _status(msg, kind = "") { const s = this.$("status"); s.textContent = msg; s.className = kind; s.title = msg; }
  _showStatus(st) {
    if (!st) return;
    let t = st.version ? `On display: ${st.playlist_name ? st.playlist_name + " " : ""}${st.version}` : "Not published yet";
    if (st.frames) t += `, ${st.frames} frame(s), ${(st.bytes / 1024).toFixed(1)} KB`;
    if (st.device_version != null) t += st.in_sync ? " | display in sync" : ` | display reports ${st.device_version}`;
    this._status(t, st.in_sync === false ? "err" : "");
  }
  _setDirty(d) { this.dirty = d; this._syncToolbar(); }

  /* -------------------------------------------------------- undo / redo */
  _snapshot() { this._syncPixels(); return JSON.stringify({ p: this.playlist, f: this.frameIdx, l: this.layerId }); }
  _pushUndo() {
    this.undoStack.push(this._snapshot());
    if (this.undoStack.length > 60) this.undoStack.shift();
    this.redoStack = [];
    this._syncToolbar();
  }
  /** Run a model change; consecutive changes with the same key within 1.2 s share one undo step. */
  _mutate(key, fn, { immediate = false } = {}) {
    const now = Date.now();
    if (key !== this._lastKey || now - this._lastT > 1200) this._pushUndo();
    this._lastKey = key;
    this._lastT = now;
    fn();
    this._setDirty(true);
    this._requestRender(immediate);
  }
  async _restore(json) {
    const s = JSON.parse(json);
    this.playlist = s.p;
    this.frameIdx = clamp(s.f, 0, this.playlist.frames.length - 1);
    this.layerId = s.l;
    this.pix.clear();
    this.dirtyPix.clear();
    this._lastKey = null;
    this._setDirty(true);
    await this._selectFrame(this.frameIdx, true);
    this._ensureThumbs();
  }
  async _undo() { if (!this.undoStack.length) return; this.redoStack.push(this._snapshot()); await this._restore(this.undoStack.pop()); this._syncToolbar(); }
  async _redo() { if (!this.redoStack.length) return; this.undoStack.push(this._snapshot()); await this._restore(this.redoStack.pop()); this._syncToolbar(); }

  /* ---------------------------------------------------------- pixel store */
  async _ensurePixelCanvases(frame) {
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
  _syncPixels() {
    for (const id of this.dirtyPix) {
      const c = this.pix.get(id);
      for (const f of this.playlist.frames) { const l = f.layers.find((x) => x.id === id); if (l && c) l.png = c.toDataURL("image/png"); }
    }
    this.dirtyPix.clear();
  }
  _activePixelLayer(create = true) {
    let l = this.layer;
    if (l && l.type === "pixels") return l;
    l = [...this.frame.layers].reverse().find((x) => x.type === "pixels");
    if (l) { this.layerId = l.id; this._renderLayers(); this._renderLayerProps(); return l; }
    if (!create) return null;
    return this._addLayer("pixels", true);
  }

  /* --------------------------------------------------------------- repeat groups */
  _groups() { return (this.playlist.groups ||= []); }
  // Groups as frame index spans [{a, b, times, g}], in playlist order. Invalid ones are not returned.
  _spans() {
    const pos = new Map(this.playlist.frames.map((f, i) => [f.id, i]));
    const spans = [];
    for (const g of this._groups()) {
      const a = pos.get(g.first), b = pos.get(g.last);
      if (a === undefined || b === undefined || a > b || !(g.times >= MIN_REPEAT)) continue;
      spans.push({ a, b, times: Math.min(MAX_REPEAT, Math.round(g.times)), g });
    }
    spans.sort((x, y) => x.a - y.a);
    const kept = [];
    for (const s of spans) if (!kept.length || s.a > kept[kept.length - 1].b) kept.push(s); // an overlapping group is dropped
    return kept;
  }
  _spanAt(i) { return this._spans().find((s) => i >= s.a && i <= s.b); }
  // Drop the groups that stopped making sense (a frame was deleted or moved out of order, or two overlap).
  _fixGroups() { this.playlist.groups = this._spans().map((s) => s.g); }
  _makeGroup(a, b, times) {
    if (!(a >= 0 && b < this.playlist.frames.length && a <= b)) { this._status("Pick an existing range of frames", "err"); return; }
    if (this._spans().some((s) => a <= s.b && b >= s.a)) { this._status("Those frames are already in a repeat group", "err"); return; }
    this._pushUndo();
    const fr = this.playlist.frames;
    this._groups().push({ first: fr[a].id, last: fr[b].id, times: clamp(Math.round(times) || MIN_REPEAT, MIN_REPEAT, MAX_REPEAT) });
    this._fixGroups();
    this.rangeFrom = null;
    this._setDirty(true);
    this._renderFrames(); this._renderFrameProps();
  }
  _ungroup(g) {
    this._pushUndo();
    this.playlist.groups = this._groups().filter((x) => x !== g);
    this._setDirty(true);
    this._renderFrames(); this._renderFrameProps();
  }

  /* --------------------------------------------------------------- frames */
  async _selectFrame(i, keepLayer = false, extend = false) {
    this.rangeFrom = extend ? (this.rangeFrom ?? this.frameIdx) : null; // shift-click: the range for a new repeat group
    this._syncPixels();
    this.frameIdx = clamp(i, 0, this.playlist.frames.length - 1);
    const f = this.frame;
    await this._ensurePixelCanvases(f);
    if (!keepLayer || !f.layers.some((l) => l.id === this.layerId)) {
      this.layerId = (f.layers.find((l) => l.type === "text") || f.layers[f.layers.length - 1] || {}).id || null;
    }
    const last = this.renders.get(f.id);
    this.boxes = structuredClone(last?.boxes || {}); this.errors = last?.errors || {}; this.resolved = last?.resolved || {};
    if (last) { try { this.comp.getContext("2d").drawImage(await loadImage(last.png), 0, 0); } catch (_) {} }
    this._renderFrames(); this._renderFrameProps(); this._renderLayers(); this._renderLayerProps();
    this._applyZoom(); this._paint(); this._requestRender(true);
  }
  _blankFrame(name) {
    const c = document.createElement("canvas"); c.width = this.w; c.height = this.h;
    return { id: uid(), name, duration_ms: 3000, background: "#000000", layers: [{ id: uid(), type: "pixels", name: "Pixels", visible: true, png: c.toDataURL("image/png") }] };
  }
  _addFrame() {
    this._pushUndo();
    const f = this._blankFrame(`Frame ${this.playlist.frames.length + 1}`);
    f.duration_ms = this.frame?.duration_ms || 3000;
    this.playlist.frames.splice(this.frameIdx + 1, 0, f);
    this._setDirty(true);
    this._selectFrame(this.frameIdx + 1);
  }
  _dupFrame() {
    this._pushUndo();
    const copy = JSON.parse(JSON.stringify(this.frame));
    copy.id = uid(); copy.name = copyName(copy.name, this.playlist.frames.map((f) => f.name));
    const ids = new Map(copy.layers.map((l) => [l.id, (l.id = uid())]));
    const last = this.renders.get(this.frame.id);
    if (last) {
      const moved = (o) => Object.fromEntries(Object.entries(o || {}).map(([k, v]) => [ids.get(k) || k, v]));
      this.renders.set(copy.id, { png: last.png, boxes: moved(last.boxes), errors: moved(last.errors), resolved: moved(last.resolved) });
    }
    this.playlist.frames.splice(this.frameIdx + 1, 0, copy);
    this._setDirty(true);
    this._selectFrame(this.frameIdx + 1);
  }
  _delFrame() {
    if (this.playlist.frames.length < 2) { this._status("A playlist needs at least one frame", "err"); return; }
    this._pushUndo();
    const gone = this.frame.id, fr = this.playlist.frames;
    for (const g of this._groups()) { // a group follows its remaining frames; one without any disappears
      if (g.first === gone && g.last === gone) g.times = 0;
      else if (g.first === gone) g.first = fr[this.frameIdx + 1].id;
      else if (g.last === gone) g.last = fr[this.frameIdx - 1].id;
    }
    this.playlist.frames.splice(this.frameIdx, 1);
    this._fixGroups();
    this._setDirty(true);
    this._selectFrame(Math.min(this.frameIdx, this.playlist.frames.length - 1));
  }
  _moveFrame(from, to) {
    const n = this.playlist.frames.length;
    if (from === to || to < 0 || to >= n) return;
    this._pushUndo();
    const [f] = this.playlist.frames.splice(from, 1);
    this.playlist.frames.splice(to, 0, f);
    this._fixGroups();
    this.frameIdx = to;
    this._setDirty(true);
    this._renderFrames(); this._renderFrameProps();
  }
  _renderFrames() {
    const fr = this.playlist.frames;
    const spans = this._spans();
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
        await this._ensurePixelCanvases(f);
        const stamp = JSON.stringify(f);
        const r = await this._ws("render_frame", { entry_id: this.entryId, frame: f });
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
  _renderLayers() {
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
  _renderLayerProps() {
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
      try { palette = (await this._ws("image_palette", { entry_id: this.entryId, path })).palette; this.palettes.set(path, palette); } catch (_) { palette = []; }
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
        const r = await this._ws("icon_search", { entry_id: this.entryId, query: text });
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
      this._mutate(`pick:${lay.id}:icon`, () => { lay.icon = "mdi:" + b.dataset.icon; }, { immediate: true });
      this.shadowRoot.querySelector('#layerProps [data-k="icon"]').value = lay.icon;
      this._requestRender(true);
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
        this._mutate(`recolor:${l.id}:${t.dataset.src}`, () => {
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
        this._mutate(`pick:${l.id}:${k}`, () => {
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
        this._mutate(`group:${g.first}:times`, () => { g.times = clamp(Math.round(t.valueAsNumber), MIN_REPEAT, MAX_REPEAT); });
        this._renderFrames();
        return;
      }
      const obj = scope === "frame" ? this.frame : this.layer;
      if (!obj) return;
      let k = t.dataset.k;
      let v = t.type === "checkbox" ? t.checked : t.type === "number" ? t.valueAsNumber : t.value;
      if (t.type === "number" && Number.isNaN(v)) return;
      if (k === "duration_s") { k = "duration_ms"; v = Math.max(40, Math.round(v * 1000)); }
      this._mutate(`${scope}:${obj.id}:${k}`, () => { obj[k] = v; });
      if (k === "name" || k === "duration_ms") { this._renderFrames(); this._renderLayers(); }
      if (obj.type === "image" && k === "fit") {
        const b = this.boxes[obj.id];
        if (b && v !== "scale") this._mutate(`${scope}:${obj.id}:size`, () => { obj.w = Math.max(1, Math.min(1024, b[2])); obj.h = Math.max(1, Math.min(1024, b[3])); });
        this._renderImageProps(obj);
      }
      if (k === "background" || k === "font" || k === "path" || k === "icon" || k === "fallback" || k === "fit" || k === "resize") this._requestRender(true);
    });
    props.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      if (b.dataset.snip) return this._insertText(b.dataset.snip);
      const row = e.target.closest(".layer");
      if (row) return this._layerAction(row.dataset.id, b.dataset.act, true) ;
      switch (b.dataset.act) {
        case "allDur": this._mutate("alldur", () => this.playlist.frames.forEach((f) => (f.duration_ms = this.frame.duration_ms))); this._renderFrames(); break;
        case "group": this._makeGroup(Number(this.$("grpFrom").value) - 1, Number(this.$("grpTo").value) - 1, Number(this.$("grpTimes").value)); break;
        case "ungroup": { const g = this._spanAt(this.frameIdx)?.g; if (g) this._ungroup(g); break; }
        case "clearLayer": this._clearLayer(); break;
        case "toggleRoles": this._showRoles = !this._showRoles; this._renderLayerProps(); break;
        case "resetSrc": { const l = this.layer; if (l?.recolor && b.dataset.src in l.recolor) { this._mutate(`recolor:${l.id}:${b.dataset.src}`, () => { delete l.recolor[b.dataset.src]; }); this._renderRecolor(); } break; }
        case "addSrc": { const l = this.layer; const v = this.$("addSrcColor").value.toLowerCase(); if (l?.type === "image") { this._palette = [...new Set([...(this._palette || []), v])]; this._renderRecolor(); } break; }
        case "tagColor": this._tagSelection(this.$("tagColor").value); break;
        case "insEnt": { const v = this.$("entPick").value.trim(); if (v) this._insertText(`{{ states('${v}') }}`); break; }
      }
    });
    props.addEventListener("click", (e) => {
      const row = e.target.closest(".layer");
      if (row && !e.target.closest("button")) { this.layerId = row.dataset.id; this._renderLayers(); this._renderLayerProps(); this._paint(); }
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
    this._mutate(`layer:${l.id}:text`, () => { l.text = ta.value; });
  }
  _insertText(s) {
    const ta = this.$("txt");
    const l = this.layer;
    if (!ta || !l) return;
    const a = ta.selectionStart ?? ta.value.length, b = ta.selectionEnd ?? a;
    ta.value = ta.value.slice(0, a) + s + ta.value.slice(b);
    ta.focus(); ta.selectionStart = ta.selectionEnd = a + s.length;
    this._mutate(`layer:${l.id}:text`, () => { l.text = ta.value; });
  }

  /* --------------------------------------------------------------- layers */
  _addLayer(type, silent = false) {
    if (!silent) this._pushUndo();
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
    this._setDirty(true);
    this._renderLayers(); this._renderLayerProps(); this._requestRender(true);
    return l;
  }
  _layerAction(id, act, fromRow) {
    const layers = this.frame.layers;
    const i = layers.findIndex((l) => l.id === id);
    if (i < 0) return;
    if (act === "vis") { this._pushUndo(); layers[i].visible = !layers[i].visible; }
    else if (act === "up" || act === "down") {
      const j = act === "up" ? i + 1 : i - 1; // list is shown top first: "up" = later in the array
      if (j < 0 || j >= layers.length) return;
      this._pushUndo(); [layers[i], layers[j]] = [layers[j], layers[i]];
    } else if (act === "del") {
      this._pushUndo(); layers.splice(i, 1);
      if (this.layerId === id) this.layerId = (layers[Math.min(i, layers.length - 1)] || {}).id || null;
    } else if (act === "dup") {
      this._syncPixels(); this._pushUndo();
      const c = JSON.parse(JSON.stringify(layers[i])); c.id = uid(); c.name = copyName(c.name, layers.map((l) => l.name));
      layers.splice(i + 1, 0, c); this.layerId = c.id;
      this._ensurePixelCanvases(this.frame);
    } else return;
    this._setDirty(true);
    this._renderLayers(); this._renderLayerProps(); this._requestRender(true);
  }
  _clearLayer() {
    const l = this._activePixelLayer(false);
    if (!l) return;
    this._pushUndo();
    const c = this.pix.get(l.id);
    c.getContext("2d").clearRect(0, 0, this.w, this.h);
    this.dirtyPix.add(l.id); this._setDirty(true); this._requestRender(true);
  }

  /* -------------------------------------------------------------- render */
  _requestRender(immediate = false) {
    clearTimeout(this._rt);
    this._rt = setTimeout(() => this._doRender(), immediate ? 0 : 120);
  }
  async _doRender() {
    if (!this.frame) return;
    const seq = ++this._seq;
    this._syncPixels();
    const frame = this.frame;
    const stamp = JSON.stringify(frame), sent = new Map(frame.layers.map((l) => [l.id, [l.x, l.y]]));
    try {
      const res = await this._ws("render_frame", { entry_id: this.entryId, frame });
      if (seq !== this._seq || frame !== this.frame) return;
      // a layer dragged on since the request keeps its box under the pointer
      for (const l of frame.layers) { const b = res.boxes[l.id], at = sent.get(l.id); if (b && at && l.type !== "pixels") { b[0] += l.x - at[0]; b[1] += l.y - at[1]; } }
      this.boxes = res.boxes; this.errors = res.errors; this.resolved = res.resolved;
      this.comp.getContext("2d").drawImage(await loadImage(res.png), 0, 0);
      this.renders.set(frame.id, { ...res, boxes: structuredClone(res.boxes), stamp });
      this._showThumb(frame);
      this._paint();
      this._updateLayerFeedback();
    } catch (e) {
      this._status("Preview failed: " + errText(e), "err");
    }
  }
  /** While something is dragged: render again as soon as the last render is back, one request at a time. */
  async _renderWhileDragging() {
    this._dragAgain = true;
    if (this._dragBusy) return;
    this._dragBusy = true;
    clearTimeout(this._rt);
    while (this._dragAgain) { this._dragAgain = false; await this._doRender(); }
    this._dragBusy = false;
  }
  _paint() {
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

  /* --------------------------------------------------------------- canvas */
  _pos(e) {
    const r = this.$("cv").getBoundingClientRect();
    return [clamp(Math.floor(((e.clientX - r.left) / r.width) * this.w), 0, this.w - 1), clamp(Math.floor(((e.clientY - r.top) / r.height) * this.h), 0, this.h - 1)];
  }
  _plot(x, y, erase) {
    const l = this._activePixelLayer();
    const lc = this.pix.get(l.id).getContext("2d");
    const cc = this.comp.getContext("2d");
    const b = this.brush, o = Math.floor(b / 2);
    if (erase) { lc.clearRect(x - o, y - o, b, b); cc.fillStyle = this.frame.background; cc.fillRect(x - o, y - o, b, b); }
    else { lc.fillStyle = this.color; lc.fillRect(x - o, y - o, b, b); cc.fillStyle = this.color; cc.fillRect(x - o, y - o, b, b); }
    this.dirtyPix.add(l.id);
  }
  _line(x0, y0, x1, y1, erase) {
    const dx = Math.abs(x1 - x0), dy = -Math.abs(y1 - y0), sx = x0 < x1 ? 1 : -1, sy = y0 < y1 ? 1 : -1;
    let err = dx + dy;
    for (;;) {
      this._plot(x0, y0, erase);
      if (x0 === x1 && y0 === y1) break;
      const e2 = 2 * err;
      if (e2 >= dy) { err += dy; x0 += sx; }
      if (e2 <= dx) { err += dx; y0 += sy; }
    }
  }
  _flood(x, y) {
    const l = this._activePixelLayer();
    const w = this.w, h = this.h;
    const cctx = this.comp.getContext("2d");
    const lctx = this.pix.get(l.id).getContext("2d");
    const layerImg = lctx.getImageData(0, 0, w, h);
    // "This layer" (default): the region is defined by the layer's own pixels, so other layers
    // (text, other pixel layers) never leave holes. "All layers": the region is what you see.
    const compImg = this.fillAll ? cctx.getImageData(0, 0, w, h) : null;
    const src = (compImg || layerImg).data;
    const at = (px, py) => (py * w + px) * 4;
    const i0 = at(x, y);
    const t = [src[i0], src[i0 + 1], src[i0 + 2], src[i0 + 3]];
    const [nr, ng, nb] = hex2rgb(this.color);
    const seen = new Uint8Array(w * h);
    const stack = [[x, y]];
    while (stack.length) {
      const [px, py] = stack.pop();
      if (px < 0 || py < 0 || px >= w || py >= h || seen[py * w + px]) continue;
      seen[py * w + px] = 1;
      const i = at(px, py);
      if (src[i] !== t[0] || src[i + 1] !== t[1] || src[i + 2] !== t[2] || src[i + 3] !== t[3]) continue;
      layerImg.data.set([nr, ng, nb, 255], i);
      if (compImg) compImg.data.set([nr, ng, nb, 255], i);
      stack.push([px + 1, py], [px - 1, py], [px, py + 1], [px, py - 1]);
    }
    lctx.putImageData(layerImg, 0, 0);
    if (compImg) cctx.putImageData(compImg, 0, 0);
    this.dirtyPix.add(l.id);
  }
  _hitText(x, y) {
    const layers = [...this.frame.layers].reverse();
    for (const l of layers) {
      const b = this.boxes[l.id];
      if ((l.type === "text" || l.type === "image" || l.type === "icon") && l.visible && b && x >= b[0] && x < b[0] + b[2] && y >= b[1] && y < b[1] + Math.max(b[3], 1)) return l;
    }
    return null;
  }
  _bindCanvas() {
    const cv = this.$("cv");
    let drag = null;
    cv.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || !this.frame || this.tool === "pan") return;
      cv.setPointerCapture(e.pointerId);
      const [x, y] = this._pos(e);
      if (this.tool === "picker") {
        const p = this.comp.getContext("2d").getImageData(x, y, 1, 1).data;
        this._setColor(rgb2hex(p[0], p[1], p[2]), true);
        return;
      }
      if (this.tool === "move") {
        const l = this._hitText(x, y);
        if (!l) return;
        if (this.layerId !== l.id) { this.layerId = l.id; this._renderLayers(); this._renderLayerProps(); }
        this._pushUndo();
        drag = { kind: "move", l, sx: x, sy: y, ox: l.x, oy: l.y };
        return;
      }
      this._pushUndo();
      this._lastKey = null;
      if (this.tool === "fill") { this._flood(x, y); this._setDirty(true); this._paint(); this._requestRender(true); return; }
      const erase = this.tool === "eraser" || e.buttons === 2;
      drag = { kind: "paint", erase, lx: x, ly: y };
      this._plot(x, y, erase);
      this._paint();
    });
    cv.addEventListener("pointermove", (e) => {
      const [x, y] = this._pos(e);
      const p = this.comp.getContext("2d").getImageData(x, y, 1, 1).data;
      this.$("coord").textContent = `x ${x}, y ${y}   ${rgb2hex(p[0], p[1], p[2])}`;
      if (!drag) return;
      if (drag.kind === "paint") {
        this._line(drag.lx, drag.ly, x, y, drag.erase);
        drag.lx = x; drag.ly = y;
        cancelAnimationFrame(this._raf);
        this._raf = requestAnimationFrame(() => this._paint());
      } else {
        const nx = drag.ox + (x - drag.sx), ny = drag.oy + (y - drag.sy);
        if (nx !== drag.l.x || ny !== drag.l.y) {
          drag.l.x = nx; drag.l.y = ny;
          const b = this.boxes[drag.l.id]; if (b) { b[0] = nx; b[1] = ny; }
          this._setDirty(true); this._paint();
          this._syncXY(drag.l);
          this._renderWhileDragging();
        }
      }
    });
    const end = () => {
      if (!drag) return;
      const kind = drag.kind;
      drag = null;
      this._setDirty(true);
      if (kind === "paint" || !this._dragBusy) this._requestRender(true);
    };
    cv.addEventListener("pointerup", end);
    cv.addEventListener("pointercancel", end);
    cv.addEventListener("contextmenu", (e) => e.preventDefault());
  }
  _syncXY(l) {
    for (const k of ["x", "y"]) { const i = this.shadowRoot.querySelector(`#layerProps [data-k="${k}"]`); if (i) i.value = l[k]; }
  }
  _key(e) {
    if (this.$("playDlg").open) { // the player owns the keyboard: no shortcut may edit what is behind it
      const act = { " ": "toggle", ArrowLeft: "prev", ArrowRight: "next" }[e.key];
      if (act && !(e.key === " " && e.composedPath()[0]?.tagName === "BUTTON")) { e.preventDefault(); this._player?.[act](); }
      return;
    }
    const path = e.composedPath();
    const typing = path.some((n) => n.tagName === "INPUT" || n.tagName === "TEXTAREA" || n.tagName === "SELECT");
    if ((e.ctrlKey || e.metaKey) && !typing) {
      if (e.key === "z" && !e.shiftKey) { e.preventDefault(); this._undo(); }
      else if (e.key === "y" || (e.key === "z" && e.shiftKey)) { e.preventDefault(); this._redo(); }
      else if (e.key === "s") { e.preventDefault(); this._save(); }
      return;
    }
    if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
    const tools = { p: "pencil", e: "eraser", f: "fill", i: "picker", v: "move" };
    if (tools[e.key.toLowerCase()]) return this._setTool(tools[e.key.toLowerCase()]);
    const l = this.layer;
    const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (d && l && (l.type === "text" || l.type === "image" || l.type === "icon")) {
      e.preventDefault();
      const s = e.shiftKey ? 8 : 1;
      this._mutate(`nudge:${l.id}`, () => { l.x += d[0] * s; l.y += d[1] * s; });
      this._syncXY(l);
    }
  }

  /* ---------------------------------------------------------------- player */
  /** Animate the playlist as the panel plays it: every frame for its display time, repeat groups unrolled, looping. */
  async _openPlayer() {
    const dlg = this.$("playDlg");
    if (dlg.open) return;
    dlg.innerHTML = `<canvas id="playCv"></canvas><div id="playBar"><div></div></div>
      <div class="row">
        <button id="playPrev" title="Previous frame (Left)">&#9198;</button><button id="playToggle" class="primary" title="Play / pause (Space)">Pause</button><button id="playNext" title="Next frame (Right)">&#9197;</button>
        <span class="hint grow" id="playInfo">Rendering…</span><button id="playClose">Close</button>
      </div>`;
    const q = (id) => dlg.querySelector("#" + id);
    q("playClose").onclick = () => dlg.close();
    dlg.showModal();
    const token = (this._playToken = (this._playToken || 0) + 1);
    this._syncPixels();
    const { w, h } = this, frames = this.playlist.frames, shots = [];
    let warnings = 0;
    let rendered = 0;
    try {
      await eachLimit(frames, PARALLEL_RENDERS, async (f, i) => {
        if (token !== this._playToken) return; // closed or reopened meanwhile
        await this._ensurePixelCanvases(f);
        this._syncPixels();
        const r = await this._ws("render_frame", { entry_id: this.entryId, frame: f });
        const src = document.createElement("canvas"); src.width = w; src.height = h;
        src.getContext("2d").drawImage(await loadImage(r.png), 0, 0);
        if (token !== this._playToken) return;
        const shot = document.createElement("canvas"); // drawn once: round LEDs are too slow to redraw every 40 ms
        paintDisplay(shot, src, w, h, { led: this.led, grid: this.grid });
        shots[i] = shot;
        if (Object.keys(r.errors || {}).length) warnings++;
        q("playInfo").textContent = `Rendering frames ${++rendered}/${frames.length}…`;
      });
    } catch (e) { if (token === this._playToken) q("playInfo").textContent = "Preview failed: " + errText(e); return; }
    if (token !== this._playToken) return;

    const order = playOrder(frames.length, this._spans());
    const ms = order.map((i) => Math.max(40, frames[i].duration_ms));
    const starts = []; let total = 0;
    for (const d of ms) { starts.push(total); total += d; }
    const cv = q("playCv"), bar = q("playBar").firstChild;
    cv.width = shots[0].width; cv.height = shots[0].height;
    let pos = 0, playing = true, since = performance.now(), done = 0; // done: ms of the current frame already played
    const show = () => {
      const i = order[pos];
      cv.getContext("2d").drawImage(shots[i], 0, 0);
      q("playInfo").textContent = `Frame ${i + 1}/${frames.length} "${frames[i].name}", ${ms[pos] / 1000} s | loop ${(total / 1000).toFixed(1)} s${warnings ? ` | ${warnings} frame(s) with template warnings` : ""}`;
    };
    const tick = (now) => {
      if (playing) {
        let t = now - since;
        if (t >= ms[pos]) { // keep the remainder, so that screen refresh steps do not add up over a loop
          const at = (starts[pos] + t) % total;
          pos = starts.findLastIndex((s) => s <= at);
          t = at - starts[pos];
          since = now - t;
          show();
        }
        done = Math.max(0, t);
      }
      bar.style.width = `${(100 * (starts[pos] + done)) / total}%`;
      this._playRaf = requestAnimationFrame(tick);
    };
    const jump = (d) => { pos = (pos + d + order.length) % order.length; done = 0; since = performance.now(); show(); };
    const toggle = () => {
      playing = !playing;
      since = performance.now() - done;
      q("playToggle").textContent = playing ? "Pause" : "Play";
    };
    this._player = { toggle, prev: () => jump(-1), next: () => jump(1) };
    q("playPrev").onclick = this._player.prev;
    q("playNext").onclick = this._player.next;
    q("playToggle").onclick = toggle;
    show();
    this._playRaf = requestAnimationFrame(tick);
  }
  _closePlayer() {
    this._playToken = (this._playToken || 0) + 1;
    cancelAnimationFrame(this._playRaf);
    this._player = null;
  }

  /* --------------------------------------------------------- save / publish */
  /** Resolves to true when the playlist is stored. */
  async _save() {
    this._syncPixels();
    try {
      await this._ws("save", { entry_id: this.entryId, playlist_id: this.playlistId, playlist: this.playlist });
      this._setDirty(false);
      this._noteFrames();
      this._status("Saved", "ok");
      return true;
    } catch (e) { this._status("Save failed: " + errText(e), "err"); return false; }
  }
  _noteFrames() {
    const p = this.playlists.find((x) => x.id === this.playlistId);
    if (p) p.frames = this.playlist.frames.length;
  }
  _renderPlaylistSelect() {
    const sel = this.$("plsel");
    sel.innerHTML = this.playlists.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}${p.active ? " (on display)" : ""}</option>`).join("");
    sel.value = this.playlistId;
    const cur = this.playlists.find((p) => p.id === this.playlistId);
    this.$("publish").title = `Save, render and send ${cur ? '"' + cur.name + '"' : "this playlist"} to the display over MQTT (replaces what is on it)`;
  }
  async _switchPlaylist(id) {
    if (!id || id === this.playlistId) return;
    if (this.dirty && !(await this._save())) { this.$("plsel").value = this.playlistId; return; }
    try { await this._loadEntry(this.entryId, id); } catch (e) { this._status(errText(e), "err"); }
  }
  async _publish(force = false) {
    this._syncPixels();
    this._status("Publishing…");
    this.$("publish").disabled = true;
    try {
      const r = await this._ws("publish", { entry_id: this.entryId, playlist_id: this.playlistId, playlist: this.playlist, force });
      this._setDirty(false);
      this.playlists = r.playlists || this.playlists;
      this._renderPlaylistSelect();
      const i = r.info;
      const enc = i.encodings.filter((e) => e === 1).length;
      const base = i.skipped ? `Unchanged (version ${i.version}), nothing sent. Shift+click to force.` : `Published "${i.playlist_name}" ${i.version}: ${i.frames} frame(s), ${(i.bytes / 1024).toFixed(1)} KB (${enc} RLE)`;
      const w = i.warnings || [];
      this._status(w.length ? `${base} | ${w.length} warning(s): ${w.join(" ; ")}` : base, w.length ? "err" : "ok");
    } catch (e) { this._status("Publish failed: " + errText(e), "err"); }
    this.$("publish").disabled = false;
  }

  /* ------------------------------------------------------------- playlists */
  _openPlaylists() {
    const dlg = this.$("plDlg");
    let armed = null; // playlist id whose Delete button is waiting for a second click
    const render = (msg = "", err = false) => {
      dlg.innerHTML = `
        <h3 style="margin-top:0">Playlists</h3>
        <div class="hint">The display holds one playlist at a time. <b>Save &amp; publish</b> sends the open playlist and replaces what is on the display.
          The card and the automatic resend follow the playlist that is on the display. Automations can switch with
          <code>led_playlist.publish</code> and <code>playlist: "${esc(this.playlists[0]?.name || "Name")}"</code>.</div>
        <div class="sec"><h4>Your playlists (${this.playlists.length})</h4>
          ${this.playlists.map((p) => `
            <div class="row" data-id="${esc(p.id)}" style="align-items:center;flex-wrap:nowrap">
              <input type="text" data-pl="name" value="${esc(p.name)}" maxlength="60" style="flex:0 0 190px;width:190px" title="Edit to rename">
              <span class="hint" style="flex:1;white-space:nowrap">${p.frames} frame(s)${p.active ? ", on display" : ""}${p.id === this.playlistId ? ", open" : ""}</span>
              <button data-pl="open" ${p.id === this.playlistId ? "disabled" : ""}>Open</button>
              <button data-pl="dup">Duplicate</button>
              <button data-pl="del" ${this.playlists.length < 2 ? "disabled" : ""}>${armed === p.id ? "Really delete?" : "Delete"}</button>
            </div>`).join("")}
        </div>
        <div class="sec"><h4>New playlist</h4>
          <div class="row"><input type="text" id="plNew" placeholder="Night" maxlength="60" style="flex:3"><button class="primary" id="plAdd">Create empty</button></div>
        </div>
        <div id="plMsg" class="hint" style="${err ? "color:var(--error-color,#c00)" : ""}">${esc(msg)}</div>
        <div class="row" style="justify-content:flex-end"><button id="plClose">Close</button></div>`;
      dlg.querySelector("#plClose").onclick = () => dlg.close();
      const apply = async (r, m) => { // r: a library result
        this.playlists = r.playlists;
        this._renderPlaylistSelect();
        render(m);
      };
      const run = async (fn) => { try { await fn(); } catch (e) { armed = null; render(errText(e), true); } };
      dlg.querySelector("#plAdd").onclick = () => run(async () => {
        const name = dlg.querySelector("#plNew").value.trim();
        if (!name) return render("Give the playlist a name", true);
        if (this.dirty && !(await this._save())) return render("Could not save the open playlist first", true);
        const r = await this._ws("playlist_create", { entry_id: this.entryId, name });
        dlg.close();
        await this._loadEntry(this.entryId, r.playlist_id);
        this._status(`Created "${r.playlist_name}"`, "ok");
      });
      dlg.querySelectorAll("[data-pl]").forEach((el) => {
        const id = el.closest("[data-id]")?.dataset.id;
        const act = el.dataset.pl;
        if (act === "name") {
          el.onchange = () => run(async () => {
            const r = await this._ws("playlist_rename", { entry_id: this.entryId, playlist_id: id, name: el.value });
            await apply(r, `Renamed to "${r.playlist_name}"`);
          });
        } else if (act === "open") {
          el.onclick = () => run(async () => { dlg.close(); await this._switchPlaylist(id); });
        } else if (act === "dup") {
          el.onclick = () => run(async () => {
            if (this.dirty && !(await this._save())) return render("Could not save the open playlist first", true);
            const src = this.playlists.find((x) => x.id === id);
            const r = await this._ws("playlist_create", { entry_id: this.entryId, name: copyName(src?.name || "Playlist", this.playlists.map((p) => p.name)), copy_from: id });
            dlg.close();
            await this._loadEntry(this.entryId, r.playlist_id);
            this._status(`Created "${r.playlist_name}"`, "ok");
          });
        } else if (act === "del") {
          el.onclick = () => run(async () => {
            if (armed !== id) { armed = id; render("Click Delete again to confirm. This cannot be undone."); setTimeout(() => { if (armed === id) { armed = null; if (dlg.open) render(); } }, 4000); return; }
            armed = null;
            const wasActive = this.playlists.find((x) => x.id === id)?.active;
            const wasOpen = id === this.playlistId;
            const r = await this._ws("playlist_delete", { entry_id: this.entryId, playlist_id: id });
            if (wasOpen) { dlg.close(); await this._loadEntry(this.entryId, r.playlist_id); }
            else await apply(r, "Deleted");
            if (wasActive) this._status("Deleted. The display keeps showing it until you publish another playlist.", "ok");
          });
        }
      });
    };
    render();
    dlg.showModal();
  }

  /* ---------------------------------------------------------------- images */
  _openImages() {
    const dlg = this.$("imgDlg");
    const render = (msg = "", err = false) => {
      dlg.innerHTML = `
        <h3 style="margin-top:0">Images</h3>
        <div class="sec"><h4>Upload</h4>
          <div class="row"><input type="file" id="imgFile" accept="image/png,image/gif,image/jpeg,image/bmp,image/webp">
          <label style="flex:2">Save as<input type="text" id="imgName" placeholder="icons/logo.png"></label><button class="primary" id="imgUp">Upload</button></div>
          <div class="hint">Up to 15 MB and 50 megapixels, so phone photos work (the original is kept; it is shrunk to at most 1024 px when drawn).
            PNG with flat colours and no anti-aliasing recolours best. For a photo, set the image layer's fit to Width or Height.</div></div>
        <div class="sec"><h4>Starter weather icons</h4>
          <div class="hint">16x16 icons named after Home Assistant weather states, drawn in role colours (sun, cloud, rain, snow, bolt, moon, wind, alert) so each part can be recoloured. Files you edited are never overwritten; untouched copies of older versions are upgraded.</div>
          <div class="row"><button id="imgWeather">Install into weather/</button></div>
          <div class="hint">Use it as: <code>weather/{{ states('weather.home') }}.png</code> with fallback <code>weather/unknown.png</code></div></div>
        <div class="sec"><h4>Your own files</h4><div class="hint">Or copy files into <code>${esc(this.imagesDir)}</code> (sub-folders allowed), then rescan.</div>
          <div class="row"><button id="imgRescan">Rescan</button></div></div>
        <div class="sec"><h4>Available (${this.images.length})</h4>
          <div style="max-height:180px;overflow:auto"><table><tr><th>File</th><th>Size</th></tr>${this.images.map((i) => `<tr><td>${esc(i.id)}</td><td>${i.w}x${i.h}</td></tr>`).join("") || `<tr><td colspan=2 class="hint">None yet.</td></tr>`}</table></div></div>
        <div id="iMsg" class="hint" style="${err ? "color:var(--error-color,#c00)" : ""}">${esc(msg)}</div>
        <div class="row" style="justify-content:flex-end"><button id="iClose">Close</button></div>`;
      const refresh = (r, m) => { this.images = r.images; this.palettes.clear(); this._renderLayerProps(); render(m); };
      dlg.querySelector("#iClose").onclick = () => dlg.close();
      dlg.querySelector("#imgRescan").onclick = async () => { try { refresh(await this._ws("images", { entry_id: this.entryId }), "Rescanned"); } catch (e) { render(errText(e), true); } };
      dlg.querySelector("#imgWeather").onclick = async () => { try { const r = await this._ws("install_weather_icons", { entry_id: this.entryId }); refresh(r, `Installed ${r.installed} new, updated ${r.updated} icon(s)`); } catch (e) { render(errText(e), true); } };
      dlg.querySelector("#imgFile").onchange = (e) => {
        const f = e.target.files[0];
        // phone names often hold characters the images folder does not take (accents, colons): swap them for "_"
        if (f && !dlg.querySelector("#imgName").value) dlg.querySelector("#imgName").value = f.name.replace(/[^A-Za-z0-9 ()._-]/g, "_").replace(/^[^A-Za-z0-9(]+/, "");
      };
      dlg.querySelector("#imgUp").onclick = async () => {
        const f = dlg.querySelector("#imgFile").files[0];
        const name = dlg.querySelector("#imgName").value.trim();
        if (!f || !name) return render("Choose a file and a name", true);
        if (f.size > 15_000_000) return render(`That file is ${(f.size / 1e6).toFixed(1)} MB, the limit is 15 MB`, true);
        const msg = dlg.querySelector("#iMsg");
        msg.textContent = `Uploading ${(f.size / 1e6).toFixed(1)} MB…`;
        try {
          // the raw file goes over HTTP (the websocket cannot carry a phone photo)
          const r = await this._hass.fetchWithAuth(`/api/led_playlist/image_upload/${encodeURIComponent(this.entryId)}?name=${encodeURIComponent(name)}`, { method: "POST", body: f });
          const body = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(body.message || `Upload failed (HTTP ${r.status})`);
          refresh(body, `Uploaded ${name}`);
        } catch (e) { render(errText(e), true); }
      };
    };
    render();
    dlg.showModal();
  }

  /* ------------------------------------------------------------ GIF import */
  _openGif() {
    const dlg = this.$("gifDlg");
    const animated = () => this.images.filter((i) => /\.(gif|webp|png)$/i.test(i.id));
    const files = (cur) => `<option value="">Choose a file…</option>` + animated().map((i) => `<option value="${esc(i.id)}" ${i.id === cur ? "selected" : ""}>${esc(i.id)} (${i.w}x${i.h})</option>`).join("");
    const sel = (k, label, list, cur) => `<label>${label}<select data-gif="${k}">${list.map(([v, n]) => `<option value="${v}" ${v === cur ? "selected" : ""}>${n}</option>`).join("")}</select></label>`;
    const num = (k, label, value, min, max, step = 1) => `<label>${label}<input type="number" data-gif="${k}" min="${min}" max="${max}" step="${step}" value="${value}"></label>`;
    const range = (k, label, value, min, max) => `<label>${label}<input type="range" data-gif="${k}" min="${min}" max="${max}" value="${value}"></label>`;
    dlg.innerHTML = `
      <h3 style="margin-top:0">Import GIF</h3>
      <div class="sec">
        <div class="row"><input type="file" id="gifFile" accept="image/gif,image/webp,image/png"><select id="gifPath" style="flex:1">${files()}</select></div>
        <canvas id="gifCv" width="768" height="384"></canvas>
        <div id="gifInfo" class="hint">Upload a GIF, or choose one already in the images folder.</div>
      </div>
      <div class="sec"><h4>Framing</h4>
        <div class="row">${sel("fit", "Fit", [["crop", "Crop to fill"], ["contain", "Whole picture, with borders"], ["stretch", "Stretch"]], "crop")}${sel("resize", "Resize", [["smooth", "Smooth"], ["crisp", "Crisp (pixel art)"]], "smooth")}
          <label class="inline">Borders <input type="color" data-gif="background" value="#000000"></label></div>
        <div class="row">${range("focus_x", "Focus left to right", 50, 0, 100)}${range("focus_y", "Focus top to bottom", 50, 0, 100)}</div>
      </div>
      <div class="sec"><h4>Timing</h4>
        <div class="row">${num("first", "From frame", 1, 1, 2000)}${num("last", "To frame (0 = end)", 0, 0, 2000)}${num("every", "Keep every Nth", 1, 1, 50)}<label>Time per frame (ms)<input type="number" data-gif="frame_ms" min="40" step="10" placeholder="original"><span id="gifOrig">&nbsp;</span></label></div>
      </div>
      <div class="sec"><h4>Colours</h4>
        <div class="row">${sel("colors", "Colours (fewer = smaller)", [["0", "All"], ["64", "64"], ["32", "32"], ["16", "16"], ["8", "8"], ["4", "4"]], "0")}
          ${range("brightness", "Brightness", 100, 20, 200)}${range("contrast", "Contrast", 100, 20, 200)}${range("saturation", "Saturation", 100, 0, 200)}</div>
      </div>
      <div class="sec"><h4>Add to</h4>
        <div class="row">${sel("target", "Where", [["new", "A new playlist"], ["here", `This playlist, after frame ${this.frameIdx + 1}`]], "new")}
          <label id="gifNameBox" style="flex:2">Playlist name<input type="text" id="gifName" maxlength="60" placeholder="GIF"></label>
          <label id="gifTimesBox" style="display:none">Play times<input type="number" id="gifTimes" min="1" max="${MAX_REPEAT}" value="1"></label></div>
      </div>
      <div id="gifMsg" class="hint" style="color:var(--error-color,#c00)"></div>
      <div class="row" style="justify-content:flex-end"><button id="gifClose">Close</button><button id="gifAdd" class="primary" disabled>Import</button></div>`;
    const q = (id) => dlg.querySelector("#" + id);
    const opt = (k) => dlg.querySelector(`[data-gif="${k}"]`);
    let result = null;
    const say = (m) => (q("gifMsg").textContent = m);
    const animate = () => {
      clearTimeout(this._gifAnim);
      let i = 0;
      const shots = result.frames.map((f) => loadImage(f.layers[0].png));
      const seq = this._gifSeq;
      const step = async () => {
        const at = i++ % shots.length;
        const im = await shots[at];
        if (seq !== this._gifSeq || !result) return;
        const src = document.createElement("canvas"); src.width = this.w; src.height = this.h;
        src.getContext("2d", { willReadFrequently: true }).drawImage(im, 0, 0);
        paintDisplay(q("gifCv"), src, this.w, this.h, { led: this.led, scale: 6 });
        this._gifAnim = setTimeout(step, result.frames[at].duration_ms);
      };
      step();
    };
    const convert = () => {
      clearTimeout(this._gifTimer);
      const path = q("gifPath").value;
      const seq = (this._gifSeq = (this._gifSeq || 0) + 1);
      clearTimeout(this._gifAnim);
      result = null; q("gifAdd").disabled = true;
      if (!path) return;
      q("gifInfo").textContent = "Converting…";
      this._gifTimer = setTimeout(async () => {
        const options = {};
        dlg.querySelectorAll("[data-gif]").forEach((el) => { if (el.dataset.gif !== "target" && el.value !== "") options[el.dataset.gif] = el.value; });
        try {
          const r = await this._ws("import_animation", { entry_id: this.entryId, path, options });
          if (seq !== this._gifSeq) return;
          result = r; say(""); q("gifAdd").disabled = false;
          const [lo, hi] = r.source.frame_ms;
          q("gifOrig").textContent = `Original: ${lo === hi ? lo : `${lo} to ${hi}`} ms. Empty keeps it.`;
          const s = r.stats;
          q("gifInfo").textContent = `Source: ${r.source.width}x${r.source.height}, ${r.source.frames} frame(s), ${(r.source.duration_ms / 1000).toFixed(2)} s. ` +
            `Result: ${s.frames} frame(s), ${(s.duration_ms / 1000).toFixed(2)} s, ${(s.bytes / 1024).toFixed(0)} KB to send` +
            (s.fits_flash ? "." : `. Too big for the display's flash (${(s.flash_limit / 1024).toFixed(0)} KB): it would be lost on reboot.`);
          q("gifInfo").style.color = s.fits_flash ? "" : "var(--error-color,#c00)";
          animate();
        } catch (e) { if (seq === this._gifSeq) { q("gifInfo").textContent = ""; say(errText(e)); } }
      }, 250);
    };
    const sync = () => {
      const stretch = opt("fit").value === "stretch", here = opt("target").value === "here";
      opt("focus_x").disabled = opt("focus_y").disabled = stretch;
      q("gifNameBox").style.display = here ? "none" : "";
      q("gifTimesBox").style.display = here ? "" : "none";
    };
    dlg.querySelectorAll("[data-gif]").forEach((el) => el.addEventListener("input", () => { sync(); if (el.dataset.gif !== "target") convert(); }));
    const nameAfter = (path) => { if (path) q("gifName").value = path.split("/").pop().replace(/\.[^.]+$/, "").slice(0, 60); };
    q("gifPath").onchange = (e) => { nameAfter(e.target.value); say(""); convert(); };
    q("gifFile").onchange = async (e) => {
      const f = e.target.files[0];
      if (!f) return;
      if (f.size > 15_000_000) return say(`That file is ${(f.size / 1e6).toFixed(1)} MB, the limit is 15 MB`);
      const name = "gif/" + f.name.replace(/[^A-Za-z0-9 ()._-]/g, "_").replace(/\.{2,}/g, ".").replace(/^[^A-Za-z0-9(]+/, "");
      say(""); q("gifInfo").textContent = "Uploading…";
      try {
        const r = await this._hass.fetchWithAuth(`/api/led_playlist/image_upload/${encodeURIComponent(this.entryId)}?name=${encodeURIComponent(name)}`, { method: "POST", body: f });
        const body = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(body.message || `Upload failed (HTTP ${r.status})`);
        this.images = body.images;
        this.palettes.clear();
        this._renderLayerProps();
        q("gifPath").innerHTML = files(name);
        nameAfter(name);
        convert();
      } catch (err) { q("gifInfo").textContent = ""; say(errText(err)); }
    };
    q("gifClose").onclick = () => dlg.close();
    q("gifAdd").onclick = async () => {
      if (!result) return;
      q("gifAdd").disabled = true;
      try {
        if (opt("target").value === "here") this._insertFrames(result.frames, Number(q("gifTimes").value) || 1);
        else await this._newPlaylistFrom(q("gifName").value.trim() || "GIF", result.frames);
        dlg.close();
      } catch (e) { say(errText(e)); q("gifAdd").disabled = false; }
    };
    sync();
    dlg.showModal();
  }
  /** Add imported frames after the current one, as one undo step; more than once makes them a repeat group. */
  _insertFrames(frames, times) {
    const list = this.playlist.frames;
    if (list.length + frames.length > 256) throw new Error(`A playlist takes 256 frames, this would make ${list.length + frames.length}`);
    this._syncPixels();
    if (JSON.stringify(this.playlist).length + JSON.stringify(frames).length > 3_500_000) throw new Error("Too much picture data for one playlist: put the GIF in a new one");
    if (times > 1 && this._spans().some((s) => this.frameIdx >= s.a && this.frameIdx < s.b)) throw new Error("Those frames would land inside a repeat group: set Play times to 1, or pick another frame");
    this._pushUndo();
    list.splice(this.frameIdx + 1, 0, ...frames);
    if (times > 1) this._groups().push({ first: frames[0].id, last: frames[frames.length - 1].id, times: clamp(times, MIN_REPEAT, MAX_REPEAT) });
    this._fixGroups();
    for (const f of frames) this.renders.set(f.id, { png: f.layers[0].png });
    this._setDirty(true);
    this._selectFrame(this.frameIdx + 1);
    this._status(`Added ${frames.length} frame(s). Undo with Ctrl+Z.`, "ok");
  }
  async _newPlaylistFrom(name, frames) {
    if (this.dirty && !(await this._save())) throw new Error("Could not save the open playlist first");
    const made = await this._ws("playlist_create", { entry_id: this.entryId, name });
    await this._ws("save", { entry_id: this.entryId, playlist_id: made.playlist_id, playlist: { version: 1, frames, groups: [] } });
    await this._loadEntry(this.entryId, made.playlist_id);
    this._status(`Created "${made.playlist_name}" with ${frames.length} frame(s). Save & publish to show it.`, "ok");
  }

  /* ----------------------------------------------------------------- fonts */
  _openFonts() {
    const dlg = this.$("fontDlg");
    const render = (msg = "", err = false) => {
      dlg.innerHTML = `
        <h3 style="margin-top:0">Fonts</h3>
        <div class="sec"><h4>Add from Google Fonts</h4>
          <div class="row">
            <label style="flex:3">Family<input type="text" id="gfFam" list="gfList" placeholder="Press Start 2P"></label>
            <label>Weight<select id="gfW">${[[100, "Thin"], [200, "Extra Light"], [300, "Light"], [400, "Regular"], [500, "Medium"], [600, "Semi Bold"], [700, "Bold"], [800, "Extra Bold"], [900, "Black"]].map(([w, n]) => `<option value="${w}" ${w === 400 ? "selected" : ""}>${w} (${n})</option>`).join("")}</select></label>
            <label class="inline"><input type="checkbox" id="gfI"> Italic</label>
          </div>
          <datalist id="gfList">${["Press Start 2P", "Silkscreen", "VT323", "Pixelify Sans", "Tiny5", "Jersey 10", "DotGothic16", "Roboto", "Roboto Mono", "Open Sans", "Inter", "Oswald", "Orbitron"].map((f) => `<option value="${f}">`).join("")}</datalist>
          <div class="row"><button class="primary" id="gfAdd">Download</button><span class="hint">Pixel fonts (Press Start 2P, Silkscreen, VT323, Pixelify Sans) look best on a 64 px panel with crisp rendering.</span></div>
        </div>
        <div class="sec"><h4>Your own font files</h4>
          <div class="hint">Copy .ttf / .otf files into <code>${esc(this.fontsDir)}</code> (sub-folders allowed), then rescan.</div>
          <div class="row"><button id="rescan">Rescan</button></div></div>
        <div class="sec"><h4>Installed (${this.fonts.length})</h4>
          <div style="max-height:200px;overflow:auto"><table><tr><th>Family</th><th>Style</th><th>Source</th></tr>${this.fonts.map((f) => `<tr><td>${esc(f.family)}</td><td>${esc(f.style)}</td><td>${esc(f.source)}</td></tr>`).join("") || `<tr><td colspan=3 class="hint">None yet. The built-in font is always available.</td></tr>`}</table></div></div>
        <div id="fMsg" class="hint" style="${err ? "color:var(--error-color,#c00)" : ""}">${esc(msg)}</div>
        <div class="row" style="justify-content:flex-end"><button id="fClose">Close</button></div>`;
      dlg.querySelector("#fClose").onclick = () => dlg.close();
      dlg.querySelector("#rescan").onclick = async () => {
        try { const r = await this._ws("fonts", { entry_id: this.entryId, rescan: true }); this.fonts = r.fonts; this._renderLayerProps(); render(`Found ${r.fonts.length} font(s)`); } catch (e) { render(errText(e), true); }
      };
      dlg.querySelector("#gfAdd").onclick = async () => {
        const family = dlg.querySelector("#gfFam").value.trim();
        if (!family) return;
        const msgEl = dlg.querySelector("#fMsg");
        msgEl.textContent = "Downloading…";
        try {
          const r = await this._ws("font_google", { entry_id: this.entryId, family, weight: Number(dlg.querySelector("#gfW").value), italic: dlg.querySelector("#gfI").checked });
          this.fonts = r.fonts; this._renderLayerProps(); render(`Added ${family}`);
        } catch (e) { render(errText(e), true); }
      };
    };
    render();
    dlg.showModal();
  }
}

/* ============================================================== Card */
class LedPlaylistCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._frames = [];
    this._order = [];
    this._i = 0;
    this._timers = [];
    this._hass = null;
    this._config = {};
  }
  static getStubConfig() { return { led: true }; }
  setConfig(config) {
    this._config = { led: true, refresh: 30, ...config };
    this.shadowRoot.innerHTML = `<style>${SHARED_CSS}
      ha-card { overflow:hidden; } .wrap { padding:${this._config.title ? "0 12px 12px" : "12px"}; }
      canvas { width:100%; display:block; border-radius:6px; background:#000; aspect-ratio:2/1; }
      .meta { display:flex; justify-content:space-between; align-items:center; font-size:12px; color:var(--secondary-text-color); margin-top:6px; min-height:24px; }
    </style>
    <ha-card ${this._config.title ? `header="${esc(this._config.title)}"` : ""}><div class="wrap">
      <canvas id="cv"></canvas><div class="meta"><span id="info">Loading…</span><button id="pub" style="display:none">Publish</button></div></div></ha-card>`;
    this.shadowRoot.getElementById("pub").onclick = () => this._publish();
  }
  set hass(h) {
    const first = !this._hass;
    this._hass = h;
    if (first && this.isConnected) this._start();
  }
  connectedCallback() { if (this._hass && !this._timers.length) this._start(); }
  disconnectedCallback() { this._stop(); }
  getCardSize() { return 4; }

  _stop() { this._timers.forEach((t) => (t.i ? clearInterval(t.id) : clearTimeout(t.id))); this._timers = []; }
  _later(fn, ms) { const t = { id: setTimeout(fn, ms), i: false }; this._timers.push(t); }
  async _start() {
    this._stop();
    await this._load();
    this._timers.push({ id: setInterval(() => this._load(), Math.max(5, this._config.refresh) * 1000), i: true });
    this._cycle();
    const pub = this.shadowRoot.getElementById("pub");
    pub.style.display = this._config.show_publish && this._hass.user?.is_admin ? "" : "none";
  }
  async _entry() {
    if (this._config.entry_id) return this._config.entry_id;
    const list = await this._hass.connection.sendMessagePromise({ type: WS + "list" });
    return list[0]?.entry_id;
  }
  async _load() {
    try {
      this._entryId = this._entryId || (await this._entry());
      if (!this._entryId) { this.shadowRoot.getElementById("info").textContent = "No LED Playlist display configured"; return; }
      const r = await this._hass.connection.sendMessagePromise({ type: WS + "preview", entry_id: this._entryId, source: this._config.source === "draft" ? "draft" : "published", ...(this._config.playlist ? { playlist_id: this._config.playlist } : {}) });
      this._w = r.width; this._h = r.height;
      this._plName = r.playlist_name;
      if (!r.frames.length) {
        this._frames = []; this._order = [];
        this.shadowRoot.getElementById("info").textContent = r.source === "published" && r.published_at && r.on_display === false
          ? `"${r.playlist_name}" is not on the display (showing: ${r.displayed_playlist || "unknown"})`
          : "Nothing published yet";
        const cv0 = this.shadowRoot.getElementById("cv");
        cv0.getContext("2d").clearRect(0, 0, cv0.width, cv0.height);
        return;
      }
      this._published_at = r.published_at;
      this._frames = await Promise.all(r.frames.map(async (f) => {
        const c = document.createElement("canvas"); c.width = r.width; c.height = r.height;
        c.getContext("2d").drawImage(await loadImage(f.png), 0, 0);
        return { c, ms: f.duration_ms, errors: Object.keys(f.errors || {}).length, flags: f.flags || 0 };
      }));
      this._order = playOrder(this._frames.length, spansFromFlags(this._frames)); // repeat groups unrolled
      this.shadowRoot.getElementById("cv").style.aspectRatio = `${r.width} / ${r.height}`;
      if (!this._shown) this._cycle();
    } catch (e) { this.shadowRoot.getElementById("info").textContent = errText(e); }
  }
  _cycle() {
    if (!this._order.length || this._shown) return;
    this._shown = true;
    const step = () => {
      if (!this.isConnected || !this._order.length) { this._shown = false; return; }
      if (this._i >= this._order.length) this._i = 0;
      const idx = this._order[this._i], f = this._frames[idx];
      const cv = this.shadowRoot.getElementById("cv");
      const css = cv.getBoundingClientRect().width || 400;
      const scale = clamp(Math.round((css * (window.devicePixelRatio || 1)) / this._w), 2, 10);
      paintDisplay(cv, f.c, this._w, this._h, { led: this._config.led, scale });
      this.shadowRoot.getElementById("info").textContent = `Frame ${idx + 1}/${this._frames.length}${f.errors ? " (template error)" : ""}${this._config.source === "draft" ? " (draft)" : this._published_at ? " | published " + new Date(this._published_at * 1000).toLocaleString() : ""}${this._plName ? " | " + this._plName : ""}`;
      this._i++;
      this._later(step, Math.max(40, f.ms));
    };
    step();
  }
  async _publish() {
    const info = this.shadowRoot.getElementById("info");
    try { await this._hass.connection.sendMessagePromise({ type: WS + "publish", entry_id: this._entryId, ...(this._config.playlist ? { playlist_id: this._config.playlist } : {}) }); info.textContent = "Published"; }
    catch (e) { info.textContent = errText(e); }
  }
}

if (!customElements.get("led-playlist-panel")) customElements.define("led-playlist-panel", LedPlaylistPanel);
if (!customElements.get("led-playlist-card")) customElements.define("led-playlist-card", LedPlaylistCard);
window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "led-playlist-card")) {
  window.customCards.push({ type: "led-playlist-card", name: "LED Playlist", description: "Live preview of an LED Playlist display (frames cycle with their display times).", preview: false });
}
