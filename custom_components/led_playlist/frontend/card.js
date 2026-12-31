// The Lovelace card: cycles through what is on the display.
import { WS, esc, clamp, loadImage, errText } from "./util.js";
import { spansFromFlags, playOrder } from "./playlist.js";
import { paintDisplay, SHARED_CSS } from "./display.js";

/* ============================================================== Card */
export class LedPlaylistCard extends HTMLElement {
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
      if (f.scale !== scale) { // painted once: round LEDs are too slow to redraw every 40 ms
        f.shot = document.createElement("canvas"); f.scale = scale;
        paintDisplay(f.shot, f.c, this._w, this._h, { led: this._config.led, scale });
      }
      cv.width = f.shot.width; cv.height = f.shot.height;
      cv.getContext("2d").drawImage(f.shot, 0, 0);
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
