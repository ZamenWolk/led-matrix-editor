// Undo and redo, and the changes that go into them. Methods of the panel (mixed into LedPlaylistPanel).
import { clamp } from "../util.js";

export const historyMethods = {
  /* -------------------------------------------------------- undo / redo */
  _snapshot() { this.syncPixels(); return JSON.stringify({ p: this.playlist, f: this.frameIdx, l: this.layerId }); },
  pushUndo() {
    this.undoStack.push(this._snapshot());
    if (this.undoStack.length > 60) this.undoStack.shift();
    this.redoStack = [];
    this._syncToolbar();
  },
  /** The next change starts an undo step of its own. */
  endUndoStep() { this._lastKey = null; },
  /** Run a model change; consecutive changes with the same key within 1.2 s share one undo step. */
  mutate(key, fn, { immediate = false } = {}) {
    const now = Date.now();
    if (key !== this._lastKey || now - this._lastT > 1200) this.pushUndo();
    this._lastKey = key;
    this._lastT = now;
    fn();
    this.setDirty(true);
    this.requestRender(immediate);
  },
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
  },
  async undo() { if (!this.undoStack.length) return; this.redoStack.push(this._snapshot()); await this._restore(this.undoStack.pop()); this._syncToolbar(); },
  async redo() { if (!this.redoStack.length) return; this.undoStack.push(this._snapshot()); await this._restore(this.redoStack.pop()); this._syncToolbar(); },
};
