// Tools, colour, swatches, zoom and the wiring of the header controls. Methods of the panel (mixed into LedPlaylistPanel).
import { SIDE_BY_SIDE, clamp, errText } from "../util.js";
import { bindSteppers } from "../steppers.js";
import { bindCanvas } from "../canvas.js";
import { openPlayer } from "../player.js";
import { openPlaylists } from "../dialogs/playlists.js";
import { openImages } from "../dialogs/images.js";
import { openGif } from "../dialogs/gif.js";
import { openFonts } from "../dialogs/fonts.js";

export const toolbarMethods = {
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
  },
  /* ------------------------------------------------------------- toolbar */
  setTool(t) {
    this.tool = t;
    // "pan" hands one-finger drags to the browser, so a zoomed preview can be scrolled; every other tool keeps them
    this.$("cv").style.touchAction = t === "pan" ? "pan-x pan-y" : "none";
    this._syncToolbar(); this.paint();
  },
  _syncToolbar() {
    this.shadowRoot.querySelectorAll("[data-tool]").forEach((b) => b.classList.toggle("active", b.dataset.tool === this.tool));
    this.$("ledToggle").classList.toggle("active", this.led);
    this.$("gridToggle").classList.toggle("active", this.grid);
    this.$("color").value = this.color;
    this.$("undo").disabled = !this.undoStack.length;
    this.$("redo").disabled = !this.redoStack.length;
    this.$("save").textContent = this.dirty ? "Save *" : "Save";
    this.$("cv").style.cursor = this.tool === "move" ? "move" : "crosshair";
  },
  setColor(c, remember) {
    this.color = c.toLowerCase();
    this.$("color").value = this.color;
    if (remember && !this.recent.includes(this.color)) {
      this.recent.unshift(this.color);
      this.recent = this.recent.slice(0, 14);
      this._renderSwatches();
    }
    if (this.tool === "picker") this.setTool("pencil");
  },
  _renderSwatches() {
    const base = ["#000000", "#ffffff", "#ff0000", "#00ff00", "#0000ff", "#ffff00", "#00ffff", "#ff00ff", "#ff8000", "#808080"];
    this.$("swatches").innerHTML = [...base, ...this.recent].map((c) => `<button class="sw" data-c="${c}" style="background:${c}" title="${c}"></button>`).join("");
  },
  _applyZoom() {
    const cv = this.$("cv");
    // stacked layout: fit the preview to the width and to ~45% of the height, so it never hides the rest
    const stacked = window.matchMedia("(max-width:900px)").matches;
    const sideBySide = window.matchMedia(SIDE_BY_SIDE).matches; // phone held sideways: the preview has its own column
    if (this.zoom === "fit") { cv.style.width = stacked && !sideBySide ? `min(100%, ${(44 * this.w / this.h).toFixed(1)}vh)` : "100%"; cv.style.maxWidth = "1100px"; }
    else { cv.style.width = this.zoom + "px"; cv.style.maxWidth = "none"; }
    cv.style.aspectRatio = `${this.w} / ${this.h}`;
  },
};
