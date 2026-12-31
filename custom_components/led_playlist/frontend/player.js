// The full preview: plays the playlist with its real timings.
import { html } from "./vendor/lit.js";
import { loadImage, eachLimit, PARALLEL_RENDERS, errText } from "./util.js";
import { playOrder } from "./playlist.js";
import { timeline } from "./motion.js";
import { paintDisplay } from "./display.js";
import { dialogRenderer } from "./views/dialog.js";

/** Animate the playlist as the panel plays it: every frame for its display time, repeat groups unrolled, looping. */
export async function openPlayer(ed) {
  const dlg = ed.$("playDlg");
  if (dlg.open) return;
  let info = "Rendering…", playing = true; // what the dialog shows; the clock is in transport()
  const say = (text) => { info = text; render(); };
  const button = (id, title, action, label) => html`<button id=${id} title=${title} @click=${() => ed.player?.[action]()}>${label}</button>`;
  const render = dialogRenderer(dlg, () => html`<canvas id="playCv"></canvas>
    <input type="range" id="playSeek" min="0" max="0" step="1" value="0" title="Position in the loop: drag to move" aria-label="Position in the loop">
    <div class="row">
      ${button("playPrev", "Previous frame (Left)", "prev", "\u23ee")}${button("playBack", "One image back (,)", "stepBack", "\u2039")}
      <button id="playToggle" class="primary" title="Play / pause (Space)" @click=${() => ed.player?.toggle()}>${playing ? "Pause" : "Play"}</button>
      ${button("playStep", "One image on (.)", "stepOn", "\u203a")}${button("playNext", "Next frame (Right)", "next", "\u23ed")}
      <span class="hint" id="playTime"></span>
      <span class="hint grow" id="playInfo">${info}</span><button id="playClose" @click=${() => dlg.close()}>Close</button>
    </div>`);
  render();
  const q = (id) => dlg.querySelector("#" + id);
  dlg.showModal();
  let closed = false;
  dlg.addEventListener("close", () => { closed = true; ed.player = null; }, { once: true });
  ed.syncPixels();
  const { w, h } = ed, frames = ed.playlist.frames, clips = [], shots = [];
  const spans = ed.spans();
  let warnings = 0, rendered = 0;
  const painted = async (png) => {
    const src = document.createElement("canvas"); src.width = w; src.height = h;
    src.getContext("2d").drawImage(await loadImage(png), 0, 0);
    const shot = document.createElement("canvas"); // drawn once: round LEDs are too slow to redraw every 40 ms
    paintDisplay(shot, src, w, h, { led: ed.led, grid: ed.grid });
    return shot;
  };
  try {
    await eachLimit(frames, PARALLEL_RENDERS, async (f, i) => {
      if (closed) return;
      await ed.ensurePixelCanvases(f);
      ed.syncPixels();
      const can_repeat = !spans.some((s) => i >= s.a && i <= s.b);
      const r = await ed.ws("animate_frame", { entry_id: ed.entryId, frame: f, can_repeat });
      if (closed) return;
      const seen = new Map(); // an animation shows the same pictures again and again
      shots[i] = [];
      for (const { png } of r.shots) {
        if (!seen.has(png)) seen.set(png, await painted(png));
        shots[i].push(seen.get(png));
      }
      clips[i] = r;
      if (Object.keys(r.errors || {}).length) warnings++;
      say(`Rendering frames ${++rendered}/${frames.length}…`);
    });
  } catch (e) { if (!closed) say("Preview failed: " + errText(e)); return; }
  if (closed) return;

  const order = timeline(clips, playOrder(frames.length, spans));
  const ms = order.map((o) => Math.max(40, o.ms));
  const starts = []; let total = 0;
  for (const d of ms) { starts.push(total); total += d; }
  transport(ed, { cv: q("playCv"), seek: q("playSeek"), time: q("playTime") }, { order, ms, starts, total }, {
    alive: () => !closed,
    paint: (ctx, { frame, shot }) => ctx.drawImage(shots[frame][shot], 0, 0),
    size: shots[0][0],
    describe: ({ frame, image, images }) => say(`Frame ${frame + 1}/${frames.length} "${frames[frame].name}", ${frames[frame].duration_ms / 1000} s${images > 1 ? `, image ${image}/${images}` : ""} | loop ${(total / 1000).toFixed(1)} s${warnings ? ` | ${warnings} frame(s) with template warnings` : ""}`),
    setPlaying: (value) => { playing = value; render(); },
  });
}

/** For every picture: its place among those of its frame, and how many the frame has. */
function numberWithinFrames(order) {
  const numbers = [];
  let start = 0;
  for (let i = 1; i <= order.length; i++) {
    if (i < order.length && !order[i].first) continue;
    for (let k = start; k < i; k++) numbers.push({ image: k - start + 1, images: i - start });
    start = i;
  }
  return numbers;
}

/** Run the clock over the pictures, and give the dialog its controls (`ed.player`, the position bar). */
function transport(ed, { cv, seek, time }, { order, ms, starts, total }, view) {
  cv.width = view.size.width; cv.height = view.size.height;
  seek.max = total;
  let pos = 0, since = performance.now(), done = 0; // done: ms of the current picture already played
  let playing = true, scrubbing = false;
  const numbers = numberWithinFrames(order);
  const show = () => {
    view.paint(cv.getContext("2d"), order[pos]);
    view.describe({ ...order[pos], ...numbers[pos] });
  };
  const moved = () => {
    if (!scrubbing) seek.value = starts[pos] + done;
    time.textContent = `${((starts[pos] + done) / 1000).toFixed(2)} s`;
  };
  /** Go to `at` ms of the loop. */
  const goTo = (at) => {
    const target = starts.findLastIndex((s) => s <= at);
    const changed = target !== pos;
    pos = target;
    done = at - starts[pos];
    since = performance.now() - done;
    if (changed) show();
  };
  const tick = (now) => {
    if (!view.alive()) return;
    if (playing && !scrubbing) {
      const t = now - since;
      if (t >= ms[pos]) { // keep the remainder, so that screen refresh steps do not add up over a loop
        const at = (starts[pos] + t) % total;
        goTo(at);
        since = now - done;
      } else done = Math.max(0, t);
    }
    moved();
    requestAnimationFrame(tick);
  };
  const setPlaying = (value) => {
    playing = value;
    since = performance.now() - done;
    view.setPlaying(value);
  };
  const place = (i) => { // to the start of picture i
    pos = (i + order.length) % order.length;
    done = 0; since = performance.now(); show();
  };
  const jump = (d) => { // to the start of the next or previous frame
    let i = pos;
    do i = (i + d + order.length) % order.length; while (!order[i].first);
    place(i);
  };
  const step = (d) => { setPlaying(false); place(pos + d); };
  seek.addEventListener("input", () => goTo(Math.min(total - 1, Number(seek.value))));
  seek.addEventListener("pointerdown", () => { scrubbing = true; });
  for (const end of ["pointerup", "pointercancel", "change"]) seek.addEventListener(end, () => { scrubbing = false; since = performance.now() - done; });
  ed.player = { toggle: () => setPlaying(!playing), prev: () => jump(-1), next: () => jump(1), stepBack: () => step(-1), stepOn: () => step(1) };
  show();
  requestAnimationFrame(tick);
}
