// Download and list fonts.
import { esc, errText } from "../util.js";

export function openFonts(ed) {
  const dlg = ed.$("fontDlg");
  const render = (msg = "", err = false) => {
    dlg.innerHTML = `
      <h3 style="margin-top:0">Fonts</h3>
      <div class="sec"><h4>Add from Google Fonts</h4>
        <div class="row">
          <label style="flex:3">Family<input type="text" id="gfFam" list="gfList" placeholder="Press Start 2P"></label>
          <label>Weight<select id="gfW">${[[100, "Thin"], [200, "Extra Light"], [300, "Light"], [400, "Regular"], [500, "Medium"], [600, "Semi Bold"], [700, "Bold"], [800, "Extra Bold"], [900, "Black"]].map(([w, n]) => `<option value="${w}" ${w === 400 ? "selected" : ""}>${w} (${n})</option>`).join("")}</select></label>
          <label class="inline"><input type="checkbox" id="gfI"> Italic</label>
        </div>
        <datalist id="gfList">${["Press Start 2P", "Silkscreen", "VT323", "Pixelify Sans", "Tiny5", "Jersey 10", "DotGothic16", "Roboto", "Roboto Mono", "Open Sans", "Inter", "Oswald", "Orbitron"].map((f) => `<option value="${f}">`).join("")}</datalist>
        <div class="row"><button class="primary" id="gfAdd">Download</button><span class="hint">Pixel fonts (Press Start 2P, Silkscreen, VT323, Pixelify Sans) look best on a 64 px panel with crisp rendering.</span></div>
      </div>
      <div class="sec"><h4>Your own font files</h4>
        <div class="hint">Copy .ttf / .otf files into <code>${esc(ed.fontsDir)}</code> (sub-folders allowed), then rescan.</div>
        <div class="row"><button id="rescan">Rescan</button></div></div>
      <div class="sec"><h4>Installed (${ed.fonts.length})</h4>
        <div style="max-height:200px;overflow:auto"><table><tr><th>Family</th><th>Style</th><th>Source</th></tr>${ed.fonts.map((f) => `<tr><td>${esc(f.family)}</td><td>${esc(f.style)}</td><td>${esc(f.source)}</td></tr>`).join("") || `<tr><td colspan=3 class="hint">None yet. The built-in font is always available.</td></tr>`}</table></div></div>
      <div id="fMsg" class="hint" style="${err ? "color:var(--error-color,#c00)" : ""}">${esc(msg)}</div>
      <div class="row" style="justify-content:flex-end"><button id="fClose">Close</button></div>`;
    dlg.querySelector("#fClose").onclick = () => dlg.close();
    dlg.querySelector("#rescan").onclick = async () => {
      try { const r = await ed.ws("fonts", { entry_id: ed.entryId, rescan: true }); ed.fonts = r.fonts; ed.renderLayerProps(); render(`Found ${r.fonts.length} font(s)`); } catch (e) { render(errText(e), true); }
    };
    dlg.querySelector("#gfAdd").onclick = async () => {
      const family = dlg.querySelector("#gfFam").value.trim();
      if (!family) return;
      const msgEl = dlg.querySelector("#fMsg");
      msgEl.textContent = "Downloading…";
      try {
        const r = await ed.ws("font_google", { entry_id: ed.entryId, family, weight: Number(dlg.querySelector("#gfW").value), italic: dlg.querySelector("#gfI").checked });
        ed.fonts = r.fonts; ed.renderLayerProps(); render(`Added ${family}`);
      } catch (e) { render(errText(e), true); }
    };
  };
  render();
  dlg.showModal();
}
