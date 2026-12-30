// Properties of a text layer.
import { html } from "../vendor/lit.js";
import { field, nameField, numberField, options } from "./fields.js";
import { feedback } from "./feedback.js";

const SNIPPETS = [
  ["time", "{{ now().strftime('%H:%M') }}"],
  ["date", "{{ now().strftime('%d/%m') }}"],
  ["round", "{{ states('sensor.x') | round(1) }}"],
  ["attr", "{{ state_attr('weather.home','temperature') }}"],
  ["if", "{% if is_state('x.y','on') %}ON{% else %}OFF{% endif %}"],
];

/** Replace the selection of the text box with `before + selection + after`, keeping the selection in between. */
function surround(ed, before, after = null) {
  const box = ed.$("txt");
  const a = box.selectionStart ?? box.value.length, b = box.selectionEnd ?? a;
  const middle = after === null ? "" : box.value.slice(a, b) + after;
  box.value = box.value.slice(0, a) + before + middle + box.value.slice(b);
  box.focus();
  if (after === null) box.selectionStart = box.selectionEnd = a + before.length;
  else { box.selectionStart = a + before.length; box.selectionEnd = b + before.length; }
  ed.setLayer("text", box.value);
}

function fontChoices(ed, current) {
  const groups = {};
  for (const f of ed.fonts) (groups[f.source] ||= []).push(f);
  const title = { google: "Google Fonts", fonts: "Local (config/led_playlist/fonts)" };
  return html`${options([["", "Built-in (default)"]], current)}
    ${Object.entries(groups).map(([source, fonts]) => html`<optgroup label=${title[source] || "Extra directory"}>${options(fonts.map((f) => [f.id, `${f.family} ${f.style}`]), current)}</optgroup>`)}
    ${current && !ed.fonts.some((f) => f.id === current) ? options([[current, `(missing) ${current}`]], current) : ""}`;
}

export function textLayer(ed, l) {
  const set = (key) => (e) => ed.setLayer(key, e.target.value);
  const check = (key, label) => html`<label class="inline"><input type="checkbox" data-scope="layer" data-k=${key} .checked=${Boolean(l[key])} @change=${(e) => ed.setLayer(key, e.target.checked)}> ${label}</label>`;
  const num = (key, label, min, max) => numberField(ed, l, key, label, min, max);
  const insertState = () => { const entity = ed.$("entPick").value.trim(); if (entity) surround(ed, `{{ states('${entity}') }}`); };
  return html`<h4>Text layer</h4>
    ${nameField(ed, l)}
    <label class="hint">Text (Home Assistant template, evaluated when you publish)<textarea id="txt" data-scope="layer" data-k="text" spellcheck="false" ${field(l.text)} @input=${set("text")}></textarea></label>
    <div class="row"><input type="text" id="entPick" list="ents" placeholder="entity_id" style="flex:1"><button data-act="insEnt" @click=${insertState}>Insert state</button></div>
    <div class="chips">${SNIPPETS.map(([label, snippet]) => html`<button data-snip=${snippet} @click=${() => surround(ed, snippet)}>${label}</button>`)}</div>
    <div class="row" style="align-items:center">
      <input type="color" id="tagColor" value="#ff0000" title="Colour for the selected text">
      <button data-act="tagColor" title="Wrap the selected text in a colour tag, [c=#rrggbb]...[/c]" @click=${() => surround(ed, `[c=${ed.$("tagColor").value}]`, "[/c]")}>Colour selection</button>
      <span class="hint" style="flex:1">Write <code>[c=#f00]red[/c]</code> to colour part of the text. A tag can hold a template, e.g. <code>[c={{ '#f00' if is_state('x.y','on') else '#0f0' }}]</code>. Type <code>[[c=</code> to show a tag as text.</span>
    </div>
    ${feedback(ed, l)}
    <div class="row">
      <label style="flex:2">Font<select data-scope="layer" data-k="font" @change=${set("font")}>${fontChoices(ed, l.font)}</select></label>
      ${num("size", "Size (px)", 3, 256)}
      <label class="inline"><input type="color" data-scope="layer" data-k="color" ${field(l.color)} @input=${set("color")}></label>
    </div>
    <div class="row">
      <label>Align<select data-scope="layer" data-k="align" @change=${set("align")}>${options([["left", "Left"], ["center", "Center"], ["right", "Right"]], l.align)}</select></label>
      <label>Vertical<select data-scope="layer" data-k="valign" @change=${set("valign")}>${options([["top", "Top"], ["middle", "Middle"], ["bottom", "Bottom"]], l.valign)}</select></label>
    </div>
    <div class="row">${check("antialias", "Anti-aliased")}${check("wrap", "Wrap")}</div>
    <div class="row">${num("x", "X", -2048, 2048)}${num("y", "Y", -2048, 2048)}${num("w", "Box W", 1, 4096)}${num("h", "Box H (0=auto)", 0, 4096)}</div>
    <div class="row">${num("line_spacing", "Line spacing", -20, 100)}
      <label style="flex:2" title="Shown instead when the template fails or gives unavailable / unknown">Fallback<input type="text" data-scope="layer" data-k="fallback" ${field(l.fallback ?? "--")} @input=${set("fallback")}></label></div>`;
}
