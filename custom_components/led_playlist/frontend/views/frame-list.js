// The column of frame thumbnails.
import { html, nothing, repeat } from "../vendor/lit.js";

export function frameList(ed) {
  const spans = ed.spans();
  const [lo, hi] = ed.rangeFrom == null ? [-1, -1] : [Math.min(ed.rangeFrom, ed.frameIdx), Math.max(ed.rangeFrom, ed.frameIdx)];
  return repeat(ed.playlist.frames, (f) => f.id, (f, i) => {
    const g = spans.find((s) => i >= s.a && i <= s.b);
    const classes = ["frame", i === ed.frameIdx && "sel", i >= lo && i <= hi && lo !== hi && "inrange", g && "ingroup", g && i === g.a && "gfirst", g && i === g.b && "glast"].filter(Boolean).join(" ");
    const tag = !g ? nothing
      : i === g.b ? html`<span class="rep" title="This group of frames plays ${g.times} times in a row">:| &times;${g.times}</span>`
      : i === g.a ? html`<span class="rep" title="Start of a repeat group">|:</span>` : nothing;
    return html`<div class=${classes} data-i=${i} draggable="true" @click=${(e) => ed.selectFrame(i, false, e.shiftKey)}>
      <img src=${ed.renders.get(f.id)?.png ?? nothing} alt="">${tag}
      <div class="cap"><span>${i + 1}. ${f.name}</span><span>${(f.duration_ms / 1000).toFixed(f.duration_ms % 1000 ? 2 : 0)}s</span></div>
    </div>`;
  });
}
