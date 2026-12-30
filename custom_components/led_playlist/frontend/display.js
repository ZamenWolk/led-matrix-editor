// Drawing a panel image, and the style shared by the panel and the card.
import { SCALE } from "./util.js";

/** Paint `src` (a w*h canvas) onto `canvas`, as plain pixels or as round LEDs. */
export function paintDisplay(canvas, src, w, h, { led = true, grid = false, scale = SCALE } = {}) {
  if (canvas.width !== w * scale) canvas.width = w * scale;
  if (canvas.height !== h * scale) canvas.height = h * scale;
  const ctx = canvas.getContext("2d");
  if (led) paintLeds(ctx, src, w, h, scale);
  else paintPixels(ctx, src, w, h, scale, grid);
}

function paintPixels(ctx, src, w, h, S, grid) {
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(src, 0, 0, w * S, h * S);
  if (!grid) return;
  ctx.strokeStyle = "rgba(128,128,128,.35)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let x = 1; x < w; x++) { ctx.moveTo(x * S + 0.5, 0); ctx.lineTo(x * S + 0.5, h * S); }
  for (let y = 1; y < h; y++) { ctx.moveTo(0, y * S + 0.5); ctx.lineTo(w * S, y * S + 0.5); }
  ctx.stroke();
}

function paintLeds(ctx, src, w, h, S) {
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, w * S, h * S);
  const d = src.getContext("2d").getImageData(0, 0, w, h).data;
  for (let i = 0; i < w * h; i++) {
    const [r, g, b] = d.subarray(i * 4, i * 4 + 3);
    ctx.fillStyle = r + g + b < 12 ? "#141414" : `rgb(${r},${g},${b})`; // an unlit LED is still visible
    ctx.beginPath();
    ctx.arc(((i % w) + 0.5) * S, (Math.floor(i / w) + 0.5) * S, S * 0.43, 0, 6.2832);
    ctx.fill();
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
