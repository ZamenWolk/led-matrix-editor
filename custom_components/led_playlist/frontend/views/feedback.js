// What the server said about the selected layer's last render: resolved template, warnings.
import { html } from "../vendor/lit.js";

export function feedback(ed, layer) {
  const warning = ed.errors[layer.id], shown = ed.resolved[layer.id];
  const used = shown !== undefined && !(layer.type !== "text" && warning?.includes("left out"));
  const note = !used ? ""
    : layer.type === "text" ? `Renders now as: ${shown}  (frozen on the display when you publish)`
    : layer.type === "icon" ? `Using icon: ${shown}  (evaluated when you publish)`
    : `Using file: ${shown}  (path is evaluated when you publish)`;
  return html`<div id="tplout" class=${warning ? "err" : "hint"}>${warning ? `Warning: ${warning}\n` : ""}${note}</div>`;
}
