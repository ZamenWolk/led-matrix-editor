// Frames and repeat groups. Methods of the panel (mixed into LedPlaylistPanel).
import { uid, clamp, loadImage } from "../util.js";
import { clampTimes, copyName, fixGroups, groupSpans, moveFrame, removeFrame } from "../playlist.js";
import { MAX_FPS } from "../motion.js";

export const framesMethods = {
  /* --------------------------------------------------------------- repeat groups */
  spans() { return groupSpans(this.playlist); },
  fixGroups() { fixGroups(this.playlist); },
  groups() { return (this.playlist.groups ||= []); },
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
  },
  ungroup(group) {
    this.pushUndo();
    this.playlist.groups = this.groups().filter((g) => g !== group);
    this.setDirty(true);
    this.render();
  },
  setGroupTimes(group, times) {
    this.mutate(`group:${group.first}:times`, () => { group.times = clampTimes(times); });
    this.render();
  },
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
  },
  _blankFrame(name) { return { id: uid(), name, duration_ms: 3000, background: "#000000", layers: [this._newLayer("pixels")] }; },
  _addFrame() {
    this.pushUndo();
    const f = this._blankFrame(`Frame ${this.playlist.frames.length + 1}`);
    f.duration_ms = this.frame?.duration_ms || 3000;
    this.playlist.frames.splice(this.frameIdx + 1, 0, f);
    this.setDirty(true);
    this.selectFrame(this.frameIdx + 1);
  },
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
  },
  _delFrame() {
    if (this.playlist.frames.length < 2) { this.status("A playlist needs at least one frame", "err"); return; }
    this.pushUndo();
    removeFrame(this.playlist, this.frameIdx);
    this.setDirty(true);
    this.selectFrame(Math.min(this.frameIdx, this.playlist.frames.length - 1));
  },
  _moveFrame(from, to) {
    const n = this.playlist.frames.length;
    if (from === to || to < 0 || to >= n) return;
    this.pushUndo();
    moveFrame(this.playlist, from, to);
    this.frameIdx = to;
    this.setDirty(true);
    this.render();
  },
  setFrame(key, value) {
    const frame = this.frame;
    this.mutate(`frame:${frame.id}:${key}`, () => { frame[key] = value; }, { immediate: key === "background" });
    this.render();
  },
  setMaxFps(value) {
    const frame = this.frame, fps = clamp(Math.round(value), 1, MAX_FPS);
    this.mutate(`frame:${frame.id}:max_fps`, () => { if (fps < MAX_FPS) frame.max_fps = fps; else delete frame.max_fps; });
    this.render();
  },
  /** Is the current frame inside a repeat group? Its own loop then cannot be one. */
  isGrouped() { return this.spans().some((s) => this.frameIdx >= s.a && this.frameIdx <= s.b); },
  setAllDurations() {
    this.mutate("alldur", () => this.playlist.frames.forEach((f) => (f.duration_ms = this.frame.duration_ms)));
    this.render();
  },
  _bindDrag() {
    const list = this.$("frames");
    let from = null;
    list.addEventListener("dragstart", (e) => { const f = e.target.closest("[data-i]"); if (f) { from = Number(f.dataset.i); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(from)); } });
    list.addEventListener("dragover", (e) => { const f = e.target.closest("[data-i]"); if (f && from !== null) { e.preventDefault(); list.querySelectorAll(".dragover").forEach((x) => x.classList.remove("dragover")); f.classList.add("dragover"); } });
    list.addEventListener("drop", (e) => { const f = e.target.closest("[data-i]"); e.preventDefault(); if (f && from !== null) this._moveFrame(from, Number(f.dataset.i)); from = null; });
    list.addEventListener("dragend", () => { from = null; list.querySelectorAll(".dragover").forEach((x) => x.classList.remove("dragover")); });
  },
};
