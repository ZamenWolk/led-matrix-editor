// Constants and small helpers, without any DOM state.

export const WS = "led_playlist/";
export const SCALE = 8; // internal canvas pixels per LED
export const SIDE_BY_SIDE = "(max-width:900px) and (max-height:500px) and (orientation:landscape)"; // same query as in the CSS
export const uid = () => Math.random().toString(36).slice(2, 14);
export const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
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
