// The layers of the current frame, top first.
import { html, repeat } from "../vendor/lit.js";

const MARK = { text: "T ", image: "\u25B6 ", icon: "\u2605 ", pixels: "\u25A6 " };

export function layerList(ed) {
  const layers = [...ed.frame.layers].reverse();
  if (!layers.length) return html`<div class="hint">No layers: add one below.</div>`;
  const action = (l, act, label, title) => html`<button data-act=${act} title=${title} @click=${(e) => { e.stopPropagation(); ed.layerAction(l.id, act); }}>${label}</button>`;
  return repeat(layers, (l) => l.id, (l) => html`
    <div class=${["layer", l.id === ed.layerId && "sel", !l.visible && "hidden"].filter(Boolean).join(" ")} data-id=${l.id} @click=${() => ed.selectLayer(l.id)}>
      ${action(l, "vis", l.visible ? "\u{1F441}" : "\u2013", "Show / hide")}
      <span class="nm">${MARK[l.type] || ""}${l.name}</span>
      ${action(l, "up", "\u2191", "Move up")}${action(l, "down", "\u2193", "Move down")}
      ${action(l, "dup", "\u2750", "Duplicate")}${action(l, "del", "\u00D7", "Delete")}
    </div>`);
}
