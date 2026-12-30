// Constants and small helpers, without any DOM state.

export const WS = "led_playlist/";
export const SCALE = 8; // internal canvas pixels per LED
export const SIDE_BY_SIDE = "(max-width:900px) and (max-height:500px) and (orientation:landscape)"; // same query as in the CSS
export const uid = () => Math.random().toString(36).slice(2, 14);
export const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
// Name of a duplicate: "X copy", then "X copy 2", "X copy 3"..., also when duplicating a copy.
export function copyName(name, taken) {
  const base = (name.replace(/( copy( \d+)?)+$/i, "") || name).slice(0, 50);
  let out = `${base} copy`;
  for (let n = 2; taken.includes(out); n++) out = `${base} copy ${n}`;
  return out;
}
// Repeat groups ("repeat signs"): consecutive frames played `times` in a row (2..255), then playback goes on.
// Wire flags (see encoding.py): bit 0 = frame starts a group, bit 1 = ends it, high byte = repeat count on the end frame.
export const MIN_REPEAT = 2, MAX_REPEAT = 255;
export function spansFromFlags(frames) {
  const spans = []; let a = null;
  frames.forEach((f, i) => {
    const w = f.flags || 0;
    if (w & 1) a = i;
    if ((w & 2) && a !== null) { spans.push({ a, b: i, times: w >> 8 }); a = null; }
  });
  return spans;
}
// Frame indices in the order one pass of the playlist shows them. spans: [{a, b, times}], sorted, no overlap.
export function playOrder(n, spans) {
  const order = []; let i = 0;
  for (const g of spans) {
    while (i < g.a) order.push(i++);
    for (let k = 0; k < g.times; k++) for (let j = g.a; j <= g.b; j++) order.push(j);
    i = g.b + 1;
  }
  while (i < n) order.push(i++);
  return order;
}
export const hex2rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
export const rgb2hex = (r, g, b) => "#" + [r, g, b].map((v) => v.toString(16).padStart(2, "0")).join("");
export const loadImage = (src) =>
  new Promise((res, rej) => {
    const im = new Image();
    im.onload = () => res(im);
    im.onerror = () => rej(new Error("image decode failed"));
    im.src = src;
  });
// Run `fn` over `items`, `n` at a time: a few renders in flight hide the round trip of a remote Home Assistant.
export const eachLimit = async (items, n, fn) => {
  let next = 0;
  await Promise.all(Array.from({ length: Math.min(n, items.length) }, async () => { while (next < items.length) { const i = next++; await fn(items[i], i); } }));
};
export const PARALLEL_RENDERS = 4;
export const errText = (e) => (e && (e.message || e.error?.message || e.code)) || String(e);
