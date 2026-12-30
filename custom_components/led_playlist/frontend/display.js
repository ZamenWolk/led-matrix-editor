// Drawing a panel image, and the style shared by the panel and the card.
import { SCALE } from "./util.js";

/** Paint `src` (a w*h canvas) onto `canvas`, as plain pixels or as round LEDs. */
export function paintDisplay(canvas, src, w, h, { led = true, grid = false, scale = SCALE } = {}) {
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

export const SHARED_CSS = `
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
