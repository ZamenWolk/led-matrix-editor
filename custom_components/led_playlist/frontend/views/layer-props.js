// The properties of the selected layer, whatever its type.
import { html, keyed } from "../vendor/lit.js";
import { nameField } from "./fields.js";
import { textLayer } from "./text-layer.js";
import { iconLayer } from "./icon-layer.js";
import { imageLayer } from "./image-layer.js";
import { motionProps } from "./motion.js";

const pixelLayer = (ed, l) => html`<h4>Pixel layer</h4>
  ${nameField(ed, l)}
  <div class="row"><button data-act="clearLayer" @click=${() => ed.clearLayer()}>Clear layer</button></div>
  <div class="hint">Paint with Pencil / Eraser / Fill. Transparent pixels show what is underneath.</div>`;

const VIEWS = { pixels: pixelLayer, text: textLayer, icon: iconLayer, image: imageLayer };

export function layerProps(ed) {
  const l = ed.layer;
  if (!l) return html`<div class="hint">Select a layer.</div>`;
  return keyed(l.id, html`${VIEWS[l.type](ed, l)}${motionProps(ed, l)}`); // new fields for another layer: nothing typed carries over
}
