// What the dialogs share.
import { html, keyed, nothing, render as renderInto } from "../vendor/lit.js";

let openings = 0;

/** A render function for one opening of `dlg`: every opening starts with fresh fields, and an answer that
    arrives after the dialog was opened again no longer touches it. */
export function dialogRenderer(dlg, view) {
  const opening = ++openings;
  dlg.opening = opening;
  return () => { if (dlg.opening === opening) renderInto(keyed(opening, view()), dlg); };
}

/** The line under a dialog's content that says how the last action went. */
export const message = (id, { text, error }) => html`<div id=${id} class="hint" style=${error ? "color:var(--error-color,#c00)" : nothing}>${text}</div>`;

export const closeRow = (dlg, id, extra = nothing) => html`<div class="row" style="justify-content:flex-end"><button id=${id} @click=${() => dlg.close()}>Close</button>${extra}</div>`;
