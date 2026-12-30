// Painting and moving layers with the pointer on the preview.
import { clamp, hex2rgb, rgb2hex } from "./util.js";

function pos(ed, e) {
  const r = ed.$("cv").getBoundingClientRect();
  return [clamp(Math.floor(((e.clientX - r.left) / r.width) * ed.w), 0, ed.w - 1), clamp(Math.floor(((e.clientY - r.top) / r.height) * ed.h), 0, ed.h - 1)];
}

function plot(ed, x, y, erase) {
  const l = ed.activePixelLayer();
  const lc = ed.pix.get(l.id).getContext("2d");
  const cc = ed.comp.getContext("2d");
  const b = ed.brush, o = Math.floor(b / 2);
  if (erase) { lc.clearRect(x - o, y - o, b, b); cc.fillStyle = ed.frame.background; cc.fillRect(x - o, y - o, b, b); }
  else { lc.fillStyle = ed.color; lc.fillRect(x - o, y - o, b, b); cc.fillStyle = ed.color; cc.fillRect(x - o, y - o, b, b); }
  ed.dirtyPix.add(l.id);
}

function line(ed, x0, y0, x1, y1, erase) {
  const dx = Math.abs(x1 - x0), dy = -Math.abs(y1 - y0), sx = x0 < x1 ? 1 : -1, sy = y0 < y1 ? 1 : -1;
  let err = dx + dy;
  for (;;) {
    plot(ed, x0, y0, erase);
    if (x0 === x1 && y0 === y1) break;
    const e2 = 2 * err;
    if (e2 >= dy) { err += dy; x0 += sx; }
    if (e2 <= dx) { err += dx; y0 += sy; }
  }
}

function flood(ed, x, y) {
  const l = ed.activePixelLayer();
  const w = ed.w, h = ed.h;
  const cctx = ed.comp.getContext("2d");
  const lctx = ed.pix.get(l.id).getContext("2d");
  const layerImg = lctx.getImageData(0, 0, w, h);
  // "This layer" (default): the region is defined by the layer's own pixels, so other layers
  // (text, other pixel layers) never leave holes. "All layers": the region is what you see.
  const compImg = ed.fillAll ? cctx.getImageData(0, 0, w, h) : null;
  const src = (compImg || layerImg).data;
  const at = (px, py) => (py * w + px) * 4;
  const i0 = at(x, y);
  const t = [src[i0], src[i0 + 1], src[i0 + 2], src[i0 + 3]];
  const [nr, ng, nb] = hex2rgb(ed.color);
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
  ed.dirtyPix.add(l.id);
}

function hitText(ed, x, y) {
  const layers = [...ed.frame.layers].reverse();
  for (const l of layers) {
    const b = ed.boxes[l.id];
    if ((l.type === "text" || l.type === "image" || l.type === "icon") && l.visible && b && x >= b[0] && x < b[0] + b[2] && y >= b[1] && y < b[1] + Math.max(b[3], 1)) return l;
  }
  return null;
}

export function bindCanvas(ed) {
  const cv = ed.$("cv");
  let drag = null, frameRequest = 0;
  cv.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !ed.frame || ed.tool === "pan") return;
    cv.setPointerCapture(e.pointerId);
    const [x, y] = pos(ed, e);
    if (ed.tool === "picker") {
      const p = ed.comp.getContext("2d").getImageData(x, y, 1, 1).data;
      ed.setColor(rgb2hex(p[0], p[1], p[2]), true);
      return;
    }
    if (ed.tool === "move") {
      const l = hitText(ed, x, y);
      if (!l) return;
      if (ed.layerId !== l.id) { ed.layerId = l.id; ed.renderLayers(); ed.renderLayerProps(); }
      ed.pushUndo();
      drag = { kind: "move", l, sx: x, sy: y, ox: l.x, oy: l.y };
      return;
    }
    ed.pushUndo();
    ed.endUndoStep();
    if (ed.tool === "fill") { flood(ed, x, y); ed.setDirty(true); ed.paint(); ed.requestRender(true); return; }
    const erase = ed.tool === "eraser" || e.buttons === 2;
    drag = { kind: "paint", erase, lx: x, ly: y };
    plot(ed, x, y, erase);
    ed.paint();
  });
  cv.addEventListener("pointermove", (e) => {
    const [x, y] = pos(ed, e);
    const p = ed.comp.getContext("2d").getImageData(x, y, 1, 1).data;
    ed.$("coord").textContent = `x ${x}, y ${y}   ${rgb2hex(p[0], p[1], p[2])}`;
    if (!drag) return;
    if (drag.kind === "paint") {
      line(ed, drag.lx, drag.ly, x, y, drag.erase);
      drag.lx = x; drag.ly = y;
      cancelAnimationFrame(frameRequest);
      frameRequest = requestAnimationFrame(() => ed.paint());
    } else {
      const nx = drag.ox + (x - drag.sx), ny = drag.oy + (y - drag.sy);
      if (nx !== drag.l.x || ny !== drag.l.y) {
        drag.l.x = nx; drag.l.y = ny;
        const b = ed.boxes[drag.l.id]; if (b) { b[0] = nx; b[1] = ny; }
        ed.setDirty(true); ed.paint();
        ed.syncXY(drag.l);
        ed.renderWhileDragging();
      }
    }
  });
  const end = () => {
    if (!drag) return;
    const kind = drag.kind;
    drag = null;
    ed.setDirty(true);
    if (kind === "paint" || !ed.dragBusy) ed.requestRender(true);
  };
  cv.addEventListener("pointerup", end);
  cv.addEventListener("pointercancel", end);
  cv.addEventListener("contextmenu", (e) => e.preventDefault());
}
