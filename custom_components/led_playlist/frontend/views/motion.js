// The "Motion" section of a layer: how it moves while its frame is shown.
import { html, nothing } from "../vendor/lit.js";
import { field, options } from "./fields.js";
import { MODES, SCROLL_DIRECTIONS, BOUNCE_DIRECTIONS, stepOf } from "../motion.js";

const HINTS = {
  scroll: "Enters on one side, leaves on the other, and starts again.",
  slide: "Goes from the layer's X / Y to the target, then stays there.",
  bounce: "Stays inside the box (dashed on the preview) and bounces off its sides.",
};

export function motionProps(ed, l) {
  const m = l.motion;
  const number = (key, label, value, min, max, apply) => html`<label>${label}<input type="number" data-scope="motion" data-k=${key} min=${min} max=${max} step="1"
    ${field(value)} @input=${(e) => !Number.isNaN(e.target.valueAsNumber) && apply(e.target.valueAsNumber)}></label>`;
  const select = (key, label, choices, value, apply) => html`<label>${label}<select data-scope="motion" data-k=${key} @change=${(e) => apply(e.target.value)}>${options(choices, value)}</select></label>`;
  return html`<h4>Motion</h4>
    ${l.type === "image" ? html`<label class="inline"><input type="checkbox" data-scope="layer" data-k="still" .checked=${!l.still} @change=${(e) => ed.setStill(!e.target.checked)}> Play the file if it is animated</label>` : nothing}
    <div class="row">
      ${select("mode", "Moves", MODES, m?.mode || "", (v) => ed.setMotionMode(v))}
      ${m ? number("speed", "Speed (px/s)", m.speed, 1, 500, (v) => ed.setMotion("speed", v)) : nothing}
      ${m && m.mode !== "slide" ? select("direction", "Direction", m.mode === "scroll" ? SCROLL_DIRECTIONS : BOUNCE_DIRECTIONS, m.direction, (v) => ed.setMotion("direction", v)) : nothing}
    </div>
    ${m?.mode === "slide" ? html`<div class="row">${number("to_x", "To X", m.to_x, -2048, 2048, (v) => ed.setMotion("to_x", v))}${number("to_y", "To Y", m.to_y, -2048, 2048, (v) => ed.setMotion("to_y", v))}</div>` : nothing}
    ${m?.mode === "bounce" ? html`<div class="row">${["X", "Y", "Width", "Height"].map((label, i) => number(`box${i}`, `Box ${label}`, m.box[i], i < 2 ? -2048 : 1, 2048, (v) => ed.setMotion("box", m.box.with(i, v))))}</div>` : nothing}
    ${m ? html`<div class="hint">${HINTS[m.mode]} ${describeStep(ed.frame, m)}</div>` : nothing}`;
}

function describeStep(frame, motion) {
  const { pixels, ms } = stepOf(motion.speed, frame.max_fps);
  return `Moves ${pixels} px at a time, ${Math.round(10000 / ms) / 10} images per second.`;
}
