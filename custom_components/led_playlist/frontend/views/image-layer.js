// Properties of an image layer: file, size, and colour replacement.
import { html, nothing, repeat } from "../vendor/lit.js";
import { field, nameField, numberField, options } from "./fields.js";
import { feedback } from "./feedback.js";

/** The file whose colours are listed: the one the last render used, when the path is a template. */
export const paletteSource = (ed, l) => ed.resolved[l.id] ?? l.path;

function colours(ed, l) {
  const palette = ed.palettes.get(paletteSource(ed, l));
  const keys = [...new Set([...(palette || []), ...(ed.extraColours.get(l.id) || []), ...Object.keys(l.recolor || {}), ...(ed.showRoles ? Object.values(ed.roles) : [])])];
  if (!keys.length) return palette ? html`<div class="hint">No colours to list: the file is missing, or it is a photo with too many colours (Add source colour still works).</div>` : nothing;
  const role = (hex) => Object.entries(ed.roles).find(([, h]) => h === hex)?.[0];
  return repeat(keys, (src) => src, (src) => html`<div class="rc"><span class="sw" style="display:inline-block;background:${src}" title=${src}></span>
    <span class="nm2">${role(src) ? role(src) + " " : ""}<span class="hint">${src}</span></span>
    <span>&rarr;</span><input type="color" data-src=${src} ${field(l.recolor?.[src] || src)} @input=${(e) => ed.recolor(src, e.target.value)}>
    <button data-act="resetSrc" data-src=${src} title="Back to the original colour" @click=${() => ed.recolor(src, src)}>&#8634;</button></div>`);
}

export function imageLayer(ed, l) {
  const set = (key) => (e) => ed.setLayer(key, e.target.value);
  const num = (key, label, min, max, step) => numberField(ed, l, key, label, min, max, step);
  const path = (key, label, placeholder, title = "") => html`
    <label class="hint" title=${title}>${label}<input type="text" data-scope="layer" data-k=${key} ${field(l[key])} @input=${set(key)} style="width:100%" placeholder=${placeholder}></label>
    <select data-pick=${key} @change=${(e) => { ed.pickFile(key, e.target.value); e.target.value = ""; }}>
      <option value="">Choose a file…</option>${ed.images.map((i) => html`<option value=${i.id}>${i.id} (${i.w}x${i.h})</option>`)}</select>`;
  const fit = l.fit || "scale";
  const size = fit === "scale" ? num("scale", "Scale (x)", 0.05, 16, 0.05)
    : fit === "width" ? html`${num("w", "Width (px)", 1, 1024)}<span class="hint">height follows</span>`
    : fit === "height" ? html`${num("h", "Height (px)", 1, 1024)}<span class="hint">width follows</span>`
    : html`${num("w", "Width (px)", 1, 1024)}${num("h", "Height (px)", 1, 1024)}`;
  const box = ed.boxes[l.id];
  return html`<h4>Image layer</h4>
    ${nameField(ed, l)}
    ${path("path", "File (relative to the images folder; template allowed)", "weather/{{ states('weather.home') }}.png")}
    ${path("fallback", "Fallback file", "weather/unknown.png", "Used when the template fails or the file does not exist")}
    ${feedback(ed, l)}
    <div class="row">${num("x", "X", -2048, 2048)}${num("y", "Y", -2048, 2048)}${num("tolerance", "Tolerance", 0, 255)}</div>
    <h4>Size</h4>
    <div class="row">
      <label title="Exact size can stretch the image; the other modes keep its proportions">Fit<select data-scope="layer" data-k="fit" @change=${set("fit")}>${options([["scale", "Scale factor"], ["width", "Width (ratio kept)"], ["height", "Height (ratio kept)"], ["exact", "Exact size"]], fit)}</select></label>
      <label title="Crisp copies pixels (best for pixel art, uneven at non-integer sizes). Smooth blends colours (best for shrinking logos and photos).">Resize<select data-scope="layer" data-k="resize" @change=${set("resize")}>${options([["crisp", "Crisp (sharp pixels)"], ["smooth", "Smooth (blend)"]], l.resize || "crisp")}</select></label>
    </div>
    <div class="row" style="align-items:flex-end">${size}</div>
    <div id="imgsize" class="hint">${box ? `Drawn at ${box[2]} x ${box[3]} px` : ""}</div>
    <h4>Colours</h4>
    <div class="hint">Each colour of the image can be replaced. Pixels within the tolerance of a colour follow it.</div>
    <div id="recolor" style="display:flex;flex-direction:column;gap:5px">${colours(ed, l)}</div>
    <div class="row"><button data-act="toggleRoles" @click=${() => ed.toggleRoles()}>${ed.showRoles ? "Hide" : "Show"} weather roles</button>
      <input type="color" id="addSrcColor" value="#ff0000" title="Source colour"><button data-act="addSrc" @click=${() => ed.addSourceColour(ed.$("addSrcColor").value)}>Add source colour</button></div>`;
}
