// Upload and list image files.
import { esc, errText } from "../util.js";

export function openImages(ed) {
  const dlg = ed.$("imgDlg");
  const render = (msg = "", err = false) => {
    dlg.innerHTML = `
      <h3 style="margin-top:0">Images</h3>
      <div class="sec"><h4>Upload</h4>
        <div class="row"><input type="file" id="imgFile" accept="image/png,image/gif,image/jpeg,image/bmp,image/webp">
        <label style="flex:2">Save as<input type="text" id="imgName" placeholder="icons/logo.png"></label><button class="primary" id="imgUp">Upload</button></div>
        <div class="hint">Up to 15 MB and 50 megapixels, so phone photos work (the original is kept; it is shrunk to at most 1024 px when drawn).
          PNG with flat colours and no anti-aliasing recolours best. For a photo, set the image layer's fit to Width or Height.</div></div>
      <div class="sec"><h4>Starter weather icons</h4>
        <div class="hint">16x16 icons named after Home Assistant weather states, drawn in role colours (sun, cloud, rain, snow, bolt, moon, wind, alert) so each part can be recoloured. Files you edited are never overwritten; untouched copies of older versions are upgraded.</div>
        <div class="row"><button id="imgWeather">Install into weather/</button></div>
        <div class="hint">Use it as: <code>weather/{{ states('weather.home') }}.png</code> with fallback <code>weather/unknown.png</code></div></div>
      <div class="sec"><h4>Your own files</h4><div class="hint">Or copy files into <code>${esc(ed.imagesDir)}</code> (sub-folders allowed), then rescan.</div>
        <div class="row"><button id="imgRescan">Rescan</button></div></div>
      <div class="sec"><h4>Available (${ed.images.length})</h4>
        <div style="max-height:180px;overflow:auto"><table><tr><th>File</th><th>Size</th></tr>${ed.images.map((i) => `<tr><td>${esc(i.id)}</td><td>${i.w}x${i.h}</td></tr>`).join("") || `<tr><td colspan=2 class="hint">None yet.</td></tr>`}</table></div></div>
      <div id="iMsg" class="hint" style="${err ? "color:var(--error-color,#c00)" : ""}">${esc(msg)}</div>
      <div class="row" style="justify-content:flex-end"><button id="iClose">Close</button></div>`;
    const refresh = (r, m) => { ed.images = r.images; ed.palettes.clear(); ed.renderLayerProps(); render(m); };
    dlg.querySelector("#iClose").onclick = () => dlg.close();
    dlg.querySelector("#imgRescan").onclick = async () => { try { refresh(await ed.ws("images", { entry_id: ed.entryId }), "Rescanned"); } catch (e) { render(errText(e), true); } };
    dlg.querySelector("#imgWeather").onclick = async () => { try { const r = await ed.ws("install_weather_icons", { entry_id: ed.entryId }); refresh(r, `Installed ${r.installed} new, updated ${r.updated} icon(s)`); } catch (e) { render(errText(e), true); } };
    dlg.querySelector("#imgFile").onchange = (e) => {
      const f = e.target.files[0];
      // phone names often hold characters the images folder does not take (accents, colons): swap them for "_"
      if (f && !dlg.querySelector("#imgName").value) dlg.querySelector("#imgName").value = f.name.replace(/[^A-Za-z0-9 ()._-]/g, "_").replace(/^[^A-Za-z0-9(]+/, "");
    };
    dlg.querySelector("#imgUp").onclick = async () => {
      const f = dlg.querySelector("#imgFile").files[0];
      const name = dlg.querySelector("#imgName").value.trim();
      if (!f || !name) return render("Choose a file and a name", true);
      if (f.size > 15_000_000) return render(`That file is ${(f.size / 1e6).toFixed(1)} MB, the limit is 15 MB`, true);
      const msg = dlg.querySelector("#iMsg");
      msg.textContent = `Uploading ${(f.size / 1e6).toFixed(1)} MB…`;
      try {
        // the raw file goes over HTTP (the websocket cannot carry a phone photo)
        const r = await ed.hassFetch(`/api/led_playlist/image_upload/${encodeURIComponent(ed.entryId)}?name=${encodeURIComponent(name)}`, { method: "POST", body: f });
        const body = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(body.message || `Upload failed (HTTP ${r.status})`);
        refresh(body, `Uploaded ${name}`);
      } catch (e) { render(errText(e), true); }
    };
  };
  render();
  dlg.showModal();
}
