// The full preview: plays the playlist with its real timings.
import { loadImage, eachLimit, PARALLEL_RENDERS, errText } from "./util.js";
import { playOrder } from "./playlist.js";
import { paintDisplay } from "./display.js";

/** Animate the playlist as the panel plays it: every frame for its display time, repeat groups unrolled, looping. */
export async function openPlayer(ed) {
  const dlg = ed.$("playDlg");
  if (dlg.open) return;
  dlg.innerHTML = `<canvas id="playCv"></canvas><div id="playBar"><div></div></div>
    <div class="row">
      <button id="playPrev" title="Previous frame (Left)">&#9198;</button><button id="playToggle" class="primary" title="Play / pause (Space)">Pause</button><button id="playNext" title="Next frame (Right)">&#9197;</button>
      <span class="hint grow" id="playInfo">Rendering…</span><button id="playClose">Close</button>
    </div>`;
  const q = (id) => dlg.querySelector("#" + id);
  q("playClose").onclick = () => dlg.close();
  dlg.showModal();
  let closed = false, frameRequest = 0;
  dlg.addEventListener("close", () => { closed = true; cancelAnimationFrame(frameRequest); ed.player = null; }, { once: true });
  ed.syncPixels();
  const { w, h } = ed, frames = ed.playlist.frames, shots = [];
  let warnings = 0, rendered = 0;
  try {
    await eachLimit(frames, PARALLEL_RENDERS, async (f, i) => {
      if (closed) return;
      await ed.ensurePixelCanvases(f);
      ed.syncPixels();
      const r = await ed.ws("render_frame", { entry_id: ed.entryId, frame: f });
      const src = document.createElement("canvas"); src.width = w; src.height = h;
      src.getContext("2d").drawImage(await loadImage(r.png), 0, 0);
      if (closed) return;
      const shot = document.createElement("canvas"); // drawn once: round LEDs are too slow to redraw every 40 ms
      paintDisplay(shot, src, w, h, { led: ed.led, grid: ed.grid });
      shots[i] = shot;
      if (Object.keys(r.errors || {}).length) warnings++;
      q("playInfo").textContent = `Rendering frames ${++rendered}/${frames.length}…`;
    });
  } catch (e) { if (!closed) q("playInfo").textContent = "Preview failed: " + errText(e); return; }
  if (closed) return;

  const order = playOrder(frames.length, ed.spans());
  const ms = order.map((i) => Math.max(40, frames[i].duration_ms));
  const starts = []; let total = 0;
  for (const d of ms) { starts.push(total); total += d; }
  const cv = q("playCv"), bar = q("playBar").firstChild;
  cv.width = shots[0].width; cv.height = shots[0].height;
  let pos = 0, playing = true, since = performance.now(), done = 0; // done: ms of the current frame already played
  const show = () => {
    const i = order[pos];
    cv.getContext("2d").drawImage(shots[i], 0, 0);
    q("playInfo").textContent = `Frame ${i + 1}/${frames.length} "${frames[i].name}", ${ms[pos] / 1000} s | loop ${(total / 1000).toFixed(1)} s${warnings ? ` | ${warnings} frame(s) with template warnings` : ""}`;
  };
  const tick = (now) => {
    if (playing) {
      let t = now - since;
      if (t >= ms[pos]) { // keep the remainder, so that screen refresh steps do not add up over a loop
        const at = (starts[pos] + t) % total;
        pos = starts.findLastIndex((s) => s <= at);
        t = at - starts[pos];
        since = now - t;
        show();
      }
      done = Math.max(0, t);
    }
    bar.style.width = `${(100 * (starts[pos] + done)) / total}%`;
    frameRequest = requestAnimationFrame(tick);
  };
  const jump = (d) => { pos = (pos + d + order.length) % order.length; done = 0; since = performance.now(); show(); };
  const toggle = () => {
    playing = !playing;
    since = performance.now() - done;
    q("playToggle").textContent = playing ? "Pause" : "Play";
  };
  ed.player = { toggle, prev: () => jump(-1), next: () => jump(1) };
  q("playPrev").onclick = ed.player.prev;
  q("playNext").onclick = ed.player.next;
  q("playToggle").onclick = toggle;
  show();
  frameRequest = requestAnimationFrame(tick);
}
