// Name, time and background of the current frame, and its repeat group.
import { html, keyed, nothing } from "../vendor/lit.js";
import { MIN_REPEAT, MAX_REPEAT } from "../playlist.js";
import { field } from "./fields.js";
import { MAX_FPS, mayAnimate } from "../motion.js";

export function frameProps(ed) {
  const f = ed.frame;
  return keyed(f.id, html`
    <h4>Frame</h4>
    <div class="row">
      <label style="flex:2">Name<input type="text" data-scope="frame" data-k="name" ${field(f.name)} @input=${(e) => ed.setFrame("name", e.target.value)}></label>
      <label>Time (s)<input type="number" min="0.04" max="3600" step="0.05" data-scope="frame" data-k="duration_s" ${field(f.duration_ms / 1000)}
        @input=${(e) => !Number.isNaN(e.target.valueAsNumber) && ed.setFrame("duration_ms", Math.max(40, Math.round(e.target.valueAsNumber * 1000)))}></label>
    </div>
    <div class="row">
      <label class="inline">Background <input type="color" data-scope="frame" data-k="background" ${field(f.background)} @input=${(e) => ed.setFrame("background", e.target.value)}></label>
      <button data-act="allDur" title="Use this display time for every frame" @click=${() => ed.setAllDurations()}>Time to all</button>
    </div>
    ${animation(ed, f)}
    ${repeatGroup(ed)}`);
}

/** For a frame whose picture changes while it is shown: how smooth, and what that costs. */
function animation(ed, f) {
  if (!mayAnimate(f)) return nothing;
  const info = ed.animInfo(f);
  const moves = f.layers.some((l) => l.visible && l.motion);
  if (!moves && !(info?.images > 1) && !info?.error) return nothing; // a still picture
  const seconds = (ms) => `${Math.round(ms / 10) / 100} s`;
  const cost = !info ? "Counting images…"
    : info.error || `${info.images} image(s), ${(info.bytes / 1024).toFixed(0)} KB${info.times > 1 ? `, the loop plays ${info.times} times` : ""}.`;
  return html`<h4>Animation</h4>
    <div class="row">
      <label title="Lower makes movement jerkier and the playlist smaller">Max images per second<input type="number" min="1" max=${MAX_FPS} step="1" data-scope="frame" data-k="max_fps" ${field(f.max_fps || MAX_FPS)}
        @input=${(e) => !Number.isNaN(e.target.valueAsNumber) && ed.setMaxFps(e.target.valueAsNumber)}></label>
      ${info?.loop_ms ? html`<button data-act="fitLoop" title="Set the display time to exactly one loop" @click=${() => ed.setFrame("duration_ms", Math.max(40, info.loop_ms))}>Time = 1 loop (${seconds(info.loop_ms)})</button>` : nothing}
    </div>
    <div class="hint" id="animInfo">${cost}</div>`;
}

function repeatGroup(ed) {
  const span = ed.spans().find((s) => ed.frameIdx >= s.a && ed.frameIdx <= s.b);
  if (span) {
    return html`<h4>Repeat group</h4>
      <div class="row">
        <span class="hint" style="flex:2">Frames ${span.a + 1} to ${span.b + 1} play in a row, then the playlist goes on.</span>
        <label>Times<input type="number" min=${MIN_REPEAT} max=${MAX_REPEAT} step="1" data-scope="group" data-k="times" ${field(span.g.times)}
          @input=${(e) => !Number.isNaN(e.target.valueAsNumber) && ed.setGroupTimes(span.g, e.target.valueAsNumber)}></label>
        <button data-act="ungroup" title="Play these frames once again" @click=${() => ed.ungroup(span.g)}>Ungroup</button>
      </div>`;
  }
  const n = ed.playlist.frames.length;
  const [from, to] = ed.rangeFrom == null ? [ed.frameIdx, Math.min(ed.frameIdx + 1, n - 1)] : [Math.min(ed.rangeFrom, ed.frameIdx), Math.max(ed.rangeFrom, ed.frameIdx)];
  const value = (id) => Number(ed.$(id).value);
  return html`<h4>Repeat group</h4>
    <div class="row">
      <label>From<input type="number" id="grpFrom" min="1" max=${n} step="1" ${field(from + 1)}></label>
      <label>To<input type="number" id="grpTo" min="1" max=${n} step="1" ${field(to + 1)}></label>
      <label>Times<input type="number" id="grpTimes" min=${MIN_REPEAT} max=${MAX_REPEAT} step="1" value="2"></label>
      <button data-act="group" title="Play frames From to To in a row, Times times, then go on (like a repeat sign on a music sheet). Shift-click frames to pick the range."
        @click=${() => ed.makeGroup(value("grpFrom") - 1, value("grpTo") - 1, value("grpTimes"))}>Group</button>
    </div>`;
}
