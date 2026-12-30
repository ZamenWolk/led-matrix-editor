// Download and list fonts.
import { html } from "../vendor/lit.js";
import { errText } from "../util.js";
import { closeRow, dialogRenderer, message } from "../views/dialog.js";

const WEIGHTS = ["Thin", "Extra Light", "Light", "Regular", "Medium", "Semi Bold", "Bold", "Extra Bold", "Black"];
const SUGGESTED = ["Press Start 2P", "Silkscreen", "VT323", "Pixelify Sans", "Tiny5", "Jersey 10", "DotGothic16", "Roboto", "Roboto Mono", "Open Sans", "Inter", "Oswald", "Orbitron"];

export function openFonts(ed) {
  const dlg = ed.$("fontDlg");
  const q = (id) => dlg.querySelector("#" + id);
  let msg = { text: "" };
  const say = (text, error = false) => { msg = { text, error }; render(); };

  const rescan = async () => {
    try { const r = await ed.ws("fonts", { entry_id: ed.entryId, rescan: true }); ed.fonts = r.fonts; ed.render(); say(`Found ${r.fonts.length} font(s)`); } catch (e) { say(errText(e), true); }
  };
  const download = async () => {
    const family = q("gfFam").value.trim();
    if (!family) return;
    say("Downloading…");
    try {
      const r = await ed.ws("font_google", { entry_id: ed.entryId, family, weight: Number(q("gfW").value), italic: q("gfI").checked });
      ed.fonts = r.fonts; ed.render(); q("gfFam").value = ""; say(`Added ${family}`);
    } catch (e) { say(errText(e), true); }
  };

  const row = (f) => html`<tr><td>${f.family}</td><td>${f.style}</td><td>${f.source}</td></tr>`;
  const render = dialogRenderer(dlg, () => html`
    <h3 style="margin-top:0">Fonts</h3>
    <div class="sec"><h4>Add from Google Fonts</h4>
      <div class="row">
        <label style="flex:3">Family<input type="text" id="gfFam" list="gfList" placeholder="Press Start 2P"></label>
        <label>Weight<select id="gfW">${WEIGHTS.map((name, i) => html`<option value=${(i + 1) * 100} ?selected=${i === 3}>${(i + 1) * 100} (${name})</option>`)}</select></label>
        <label class="inline"><input type="checkbox" id="gfI"> Italic</label>
      </div>
      <datalist id="gfList">${SUGGESTED.map((f) => html`<option value=${f}></option>`)}</datalist>
      <div class="row"><button class="primary" id="gfAdd" @click=${download}>Download</button><span class="hint">Pixel fonts (Press Start 2P, Silkscreen, VT323, Pixelify Sans) look best on a 64 px panel with crisp rendering.</span></div>
    </div>
    <div class="sec"><h4>Your own font files</h4>
      <div class="hint">Copy .ttf / .otf files into <code>${ed.fontsDir}</code> (sub-folders allowed), then rescan.</div>
      <div class="row"><button id="rescan" @click=${rescan}>Rescan</button></div></div>
    <div class="sec"><h4>Installed (${ed.fonts.length})</h4>
      <div style="max-height:200px;overflow:auto"><table><tbody><tr><th>Family</th><th>Style</th><th>Source</th></tr>${ed.fonts.length ? ed.fonts.map(row)
        : html`<tr><td colspan="3" class="hint">None yet. The built-in font is always available.</td></tr>`}</tbody></table></div></div>
    ${message("fMsg", msg)}
    ${closeRow(dlg, "fClose")}`);
  render();
  dlg.showModal();
}
