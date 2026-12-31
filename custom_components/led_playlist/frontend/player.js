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
  let info = "Rendering…", playing = true;
  const say = (text) => { info = text; render(); };
  const render = dialogRenderer(dlg, () => html`<canvas id="playCv"></canvas><div id="playBar"><div></div></div>
    <div class="row">
      <button id="playPrev" title="Previous frame (Left)" @click=${() => ed.player?.prev()}>&#9198;</button><button id="playToggle" class="primary" title="Play / pause (Space)" @click=${() => ed.player?.toggle()}>${playing ? "Pause" : "Play"}</button><button id="playNext" title="Next frame (Right)" @click=${() => ed.player?.next()}>&#9197;</button>
      <span class="hint grow" id="playInfo">${info}</span><button id="playClose" @click=${() => dlg.close()}>Close</button>
    </div>`);
  render();
  const q = (id) => dlg.querySelector("#" + id);
  dlg.showModal();
  let closed = false, frameRequest = 0;
  dlg.addEventListener("close", () => { closed = true; cancelAnimationFrame(frameRequest); ed.player = null; }, { once: true });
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
  const cv = q("playCv"), bar = q("playBar").firstChild;
  cv.width = shots[0][0].width; cv.height = shots[0][0].height;
  let pos = 0, since = performance.now(), done = 0; // done: ms of the current frame already played
  const show = () => {
    const { frame: i, shot } = order[pos];
    cv.getContext("2d").drawImage(shots[i][shot], 0, 0);
    say(`Frame ${i + 1}/${frames.length} "${frames[i].name}", ${frames[i].duration_ms / 1000} s | loop ${(total / 1000).toFixed(1)} s${warnings ? ` | ${warnings} frame(s) with template warnings` : ""}`);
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
  const jump = (d) => { // to the start of the next or previous frame
    do pos = (pos + d + order.length) % order.length; while (!order[pos].first);
    done = 0; since = performance.now(); show();
  };
  const toggle = () => {
    playing = !playing;
    since = performance.now() - done;
    render();
  };
  ed.player = { toggle, prev: () => jump(-1), next: () => jump(1) };
  show();
  frameRequest = requestAnimationFrame(tick);
}
