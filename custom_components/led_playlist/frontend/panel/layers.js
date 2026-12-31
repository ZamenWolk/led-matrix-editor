// Layers, their properties and the pixel canvases. Methods of the panel (mixed into LedPlaylistPanel).
import { uid, clamp, loadImage } from "../util.js";
import { copyName, fitToDisplay, newLayer } from "../playlist.js";
import { defaultMotion } from "../motion.js";

export const layersMethods = {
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
  },
  syncPixels() {
    for (const id of this.dirtyPix) {
      const c = this.pix.get(id);
      for (const f of this.playlist.frames) { const l = f.layers.find((x) => x.id === id); if (l && c) l.png = c.toDataURL("image/png"); }
    }
    this.dirtyPix.clear();
  },
  activePixelLayer(create = true) {
    let l = this.layer;
    if (l && l.type === "pixels") return l;
    l = [...this.frame.layers].reverse().find((x) => x.type === "pixels");
    if (l) { this.layerId = l.id; this.render(); return l; }
    if (!create) return null;
    return this._addLayer("pixels", true);
  },
  _emptyPng() {
    const c = document.createElement("canvas"); c.width = this.w; c.height = this.h;
    return c.toDataURL("image/png");
  },
  _newLayer(type) { return newLayer(type, { id: uid(), width: this.w, png: type === "pixels" ? this._emptyPng() : undefined }); },
  /** The image files changed: their colours have to be read again. */
  setImages(images) {
    this.images = images;
    this.palettes.clear();
    this.render();
  },
  /* ---------------------------------------------------- layer properties */
  selectLayer(id) {
    this.layerId = id;
    this.render();
    this.paint();
  },
  setLayer(key, value) {
    const l = this.layer;
    const immediate = ["font", "path", "icon", "fallback", "fit", "resize"].includes(key);
    this.mutate(`layer:${l.id}:${key}`, () => { l[key] = value; }, { immediate });
    const box = this.boxes[l.id];
    if (l.type === "image" && key === "fit" && value !== "scale" && box) { // start from the size it has now
      this.mutate(`layer:${l.id}:size`, () => { l.w = clamp(box[2], 1, 1024); l.h = clamp(box[3], 1, 1024); }, { immediate });
    }
    this.render();
  },
  pickFile(key, file) {
    const l = this.layer;
    if (!l || !file) return;
    this.mutate(`pick:${l.id}:${key}`, () => {
      l[key] = file;
      if (key === "path") fitToDisplay(l, this.images.find((i) => i.id === file), this.w, this.h);
    }, { immediate: true });
    this.render();
  },
  /* --------------------------------------------------------------- motion */
  setMotionMode(mode) {
    const l = this.layer;
    this.mutate(`motion:${l.id}:mode`, () => {
      const motion = defaultMotion(mode, l, this.w, this.h);
      if (motion) l.motion = motion;
      else delete l.motion;
      if (mode === "scroll" && l.type === "text") l.wrap = false; // a ticker is one long line
    }, { immediate: true });
    this.render();
    this.paint();
  },
  setMotion(key, value) {
    const l = this.layer;
    this.mutate(`motion:${l.id}:${key}`, () => { l.motion = { ...l.motion, [key]: value }; });
    this.render();
    this.paint();
  },
  setStill(still) {
    const l = this.layer;
    this.mutate(`still:${l.id}`, () => { if (still) l.still = true; else delete l.still; });
    this.render();
  },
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
  },
  addSourceColour(colour) {
    const id = this.layer.id;
    this.extraColours.set(id, new Set([...(this.extraColours.get(id) || []), colour.toLowerCase()]));
    this.render();
  },
  toggleRoles() {
    this.showRoles = !this.showRoles;
    this.render();
  },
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
  },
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
  },
  clearLayer() {
    const l = this.activePixelLayer(false);
    if (!l) return;
    this.pushUndo();
    const c = this.pix.get(l.id);
    c.getContext("2d").clearRect(0, 0, this.w, this.h);
    this.dirtyPix.add(l.id); this.setDirty(true); this.requestRender(true);
  },
};
