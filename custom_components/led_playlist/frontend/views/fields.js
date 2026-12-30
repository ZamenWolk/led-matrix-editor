// Bindings shared by the property views.
import { Directive, directive, html, noChange, PartType } from "../vendor/lit.js";

class Field extends Directive {
  constructor(info) {
    super(info);
    if (info.type !== PartType.ELEMENT) throw new Error("field() goes on the element itself");
  }
  render(_value) { return noChange; }
  update(part, [value]) {
    const el = part.element;
    // the field being typed in is left alone: "1." or a value about to be clamped must not be rewritten under the cursor
    if (el.getRootNode().activeElement !== el && el.value !== String(value)) el.value = value;
    return noChange;
  }
}
/** `<input ${field(value)}>`: keep a form field showing the model. */
export const field = directive(Field);

/** <option>s of a select; `choices` is [[value, label], ...]. */
export const options = (choices, current) => choices.map(([value, label]) => html`<option value=${value} .selected=${value === current}>${label}</option>`);

/** A labelled number field bound to `layer[key]`. */
export const numberField = (ed, layer, key, label, min, max, step = 1) => html`<label>${label}<input type="number" data-scope="layer" data-k=${key} min=${min} max=${max} step=${step}
  ${field(layer[key])} @input=${(e) => !Number.isNaN(e.target.valueAsNumber) && ed.setLayer(key, e.target.valueAsNumber)}></label>`;

export const nameField = (ed, layer) => html`<label class="hint">Name<input type="text" data-scope="layer" data-k="name" ${field(layer.name)}
  @input=${(e) => ed.setLayer("name", e.target.value)} style="width:100%"></label>`;
