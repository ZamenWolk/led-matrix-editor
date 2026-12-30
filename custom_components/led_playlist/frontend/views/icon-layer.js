// Properties of an icon layer, with the Material Design Icons search.
import { html } from "../vendor/lit.js";
import { errText } from "../util.js";
import { field, nameField, numberField } from "./fields.js";
import { feedback } from "./feedback.js";

let debounce = 0;

/** Search as the user types; the answer is kept on the editor, for the layer that asked. */
function search(ed, layer, query) {
  clearTimeout(debounce);
  debounce = setTimeout(async () => {
    const found = { layerId: layer.id, query, icons: [], error: "" };
    if (query) {
      try { found.icons = (await ed.ws("icon_search", { entry_id: ed.entryId, query })).icons; } catch (e) { found.error = errText(e); }
    }
    if (ed.$("iconQ")?.value.trim() !== query) return; // a newer search, or another layer
    ed.iconSearch = found;
    ed.render();
  }, 250);
}

function results(ed, l) {
  if (!ed.iconsAvailable) return html`<span class="hint">Material icons are not available on this Home Assistant.</span>`;
  const found = ed.iconSearch;
  if (found?.layerId !== l.id || !found.query) return "";
  if (found.error) return html`<span class="hint">${found.error}</span>`;
  if (!found.icons.length) return html`<span class="hint">No icon found.</span>`;
  return found.icons.map((i) => html`<button data-icon=${i.name} title=${i.name} style="padding:4px" @click=${() => ed.setLayer("icon", "mdi:" + i.name)}>
    <svg viewBox="0 0 24 24" width="26" height="26"><path d=${i.path} fill="currentColor"></path></svg></button>`);
}

export function iconLayer(ed, l) {
  const set = (key) => (e) => ed.setLayer(key, e.target.value);
  const num = (key, label, min, max) => numberField(ed, l, key, label, min, max);
  return html`<h4>Icon layer</h4>
    ${nameField(ed, l)}
    <label class="hint">Icon (<code>mdi:name</code>; template allowed)<input type="text" data-scope="layer" data-k="icon" ${field(l.icon)} @input=${set("icon")} style="width:100%" placeholder="mdi:thermometer or {{ state_attr('sensor.x', 'icon') }}"></label>
    <label class="hint">Search Material Design Icons<input type="search" id="iconQ" placeholder="weather, thermometer, wifi..." style="width:100%" ?disabled=${!ed.iconsAvailable} @input=${(e) => search(ed, l, e.target.value.trim())}></label>
    <div id="iconRes" style="display:flex;flex-wrap:wrap;gap:4px;max-height:170px;overflow:auto">${results(ed, l)}</div>
    <label class="hint" title="Used when the template fails or the icon does not exist">Fallback icon<input type="text" data-scope="layer" data-k="fallback" ${field(l.fallback)} @input=${set("fallback")} style="width:100%" placeholder="mdi:help-circle-outline"></label>
    ${feedback(ed, l)}
    <div class="row">${num("size", "Size (px)", 6, 256)}${num("x", "X", -2048, 2048)}${num("y", "Y", -2048, 2048)}
      <label>Colour<input type="color" data-scope="layer" data-k="color" ${field(l.color)} @input=${set("color")}></label></div>
    <label class="inline"><input type="checkbox" data-scope="layer" data-k="antialias" .checked=${Boolean(l.antialias)} @change=${(e) => ed.setLayer("antialias", e.target.checked)}> Anti-aliased</label>
    <div class="hint">One colour per icon. Thin strokes look better anti-aliased; untick it for hard-edged pixels. For a multi-colour picture use an image layer. An entity's own icon: <code>{{ state_attr('sensor.x', 'icon') }}</code>.</div>`;
}
