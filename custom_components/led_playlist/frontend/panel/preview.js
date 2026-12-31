// Server renders, thumbnails and painting the preview. Methods of the panel (mixed into LedPlaylistPanel).
import { SCALE, loadImage, eachLimit, PARALLEL_RENDERS, errText } from "../util.js";
import { paintDisplay } from "../display.js";

export const previewMethods = {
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
  },
  /** Image count, size and loop time of the current frame; asked again when it changes, the old answer meanwhile. */
  animInfo(frame) {
    this.syncPixels();
    const can_repeat = !this.isGrouped();
    const key = JSON.stringify([frame, can_repeat]);
    if (this._animKey !== key) {
      this._animKey = key;
      clearTimeout(this._animTimer);
      this._animTimer = setTimeout(async () => {
        let info;
        try { info = await this.ws("animate_frame", { entry_id: this.entryId, frame, can_repeat, pictures: false }); } catch (e) { info = { error: errText(e) }; }
        if (this._animKey !== key) return;
        this._anim = { id: frame.id, info };
        this.render();
      }, 400);
    }
    return this._anim?.id === frame.id ? this._anim.info : null;
  },
  /* -------------------------------------------------------------- render */
  requestRender(immediate = false) {
    clearTimeout(this._rt);
    this._rt = setTimeout(() => this._doRender(), immediate ? 0 : 120);
  },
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
  },
  /** While something is dragged: render again as soon as the last render is back, one request at a time. */
  async renderWhileDragging() {
    this._dragAgain = true;
    if (this.dragBusy) return;
    this.dragBusy = true;
    clearTimeout(this._rt);
    while (this._dragAgain) { this._dragAgain = false; await this._doRender(); }
    this.dragBusy = false;
  },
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
    if (l?.motion?.mode === "bounce") drawBox(l.motion.box, true);
    if (l?.motion?.mode === "slide") { // where it ends up
      const b = this.boxes[l.id];
      drawBox(b ? [b[0] + l.motion.to_x - (l.x || 0), b[1] + l.motion.to_y - (l.y || 0), b[2], b[3]] : [l.motion.to_x, l.motion.to_y, 2, 2], false);
    }
    if (this.tool === "move") for (const [id, b] of Object.entries(this.boxes)) if (!l || id !== l.id) drawBox(b, false);
  },
};
