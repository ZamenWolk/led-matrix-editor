// Upload and list image files.
import { html } from "../vendor/lit.js";
import { errText } from "../util.js";
import { closeRow, dialogRenderer, message } from "../views/dialog.js";
import { uploadImage } from "../upload.js";

export function openImages(ed) {
  const dlg = ed.$("imgDlg");
  const q = (id) => dlg.querySelector("#" + id);
  let msg = { text: "" };
  const say = (text, error = false) => { msg = { text, error }; render(); };
  const refresh = (r, text) => { ed.setImages(r.images); say(text); };

  const rescan = async () => { try { refresh(await ed.ws("images", { entry_id: ed.entryId }), "Rescanned"); } catch (e) { say(errText(e), true); } };
  const weather = async () => { try { const r = await ed.ws("install_weather_icons", { entry_id: ed.entryId }); refresh(r, `Installed ${r.installed} new, updated ${r.updated} icon(s)`); } catch (e) { say(errText(e), true); } };
  const picked = (e) => {
    const f = e.target.files[0];
    // phone names often hold characters the images folder does not take (accents, colons): swap them for "_"
    if (f && !q("imgName").value) q("imgName").value = f.name.replace(/[^A-Za-z0-9 ()._-]/g, "_").replace(/^[^A-Za-z0-9(]+/, "");
  };
  const upload = async () => {
    const f = q("imgFile").files[0];
    const name = q("imgName").value.trim();
    if (!f || !name) return say("Choose a file and a name", true);
    if (f.size > 15_000_000) return say(`That file is ${(f.size / 1e6).toFixed(1)} MB, the limit is 15 MB`, true);
    say(`Uploading ${(f.size / 1e6).toFixed(1)} MB…`);
    try {
      const body = await uploadImage(ed, name, f);
      q("imgFile").value = q("imgName").value = "";
      refresh(body, `Uploaded ${name}`);
    } catch (e) { say(errText(e), true); }
  };

  const render = dialogRenderer(dlg, () => html`
    <h3 style="margin-top:0">Images</h3>
    <div class="sec"><h4>Upload</h4>
      <div class="row"><input type="file" id="imgFile" accept="image/png,image/gif,image/jpeg,image/bmp,image/webp" @change=${picked}>
      <label style="flex:2">Save as<input type="text" id="imgName" placeholder="icons/logo.png"></label><button class="primary" id="imgUp" @click=${upload}>Upload</button></div>
      <div class="hint">Up to 15 MB and 50 megapixels, so phone photos work (the original is kept; it is shrunk to at most 1024 px when drawn).
        PNG with flat colours and no anti-aliasing recolours best. For a photo, set the image layer's fit to Width or Height.</div></div>
    <div class="sec"><h4>Starter weather icons</h4>
      <div class="hint">16x16 icons named after Home Assistant weather states, drawn in role colours (sun, cloud, rain, snow, bolt, moon, wind, alert) so each part can be recoloured. Files you edited are never overwritten; untouched copies of older versions are upgraded.</div>
      <div class="row"><button id="imgWeather" @click=${weather}>Install into weather/</button></div>
      <div class="hint">Use it as: <code>${"weather/{{ states('weather.home') }}.png"}</code> with fallback <code>weather/unknown.png</code></div></div>
    <div class="sec"><h4>Your own files</h4><div class="hint">Or copy files into <code>${ed.imagesDir}</code> (sub-folders allowed), then rescan.</div>
      <div class="row"><button id="imgRescan" @click=${rescan}>Rescan</button></div></div>
    <div class="sec"><h4>Available (${ed.images.length})</h4>
      <div style="max-height:180px;overflow:auto"><table><tbody><tr><th>File</th><th>Size</th></tr>${ed.images.length ? ed.images.map((i) => html`<tr><td>${i.id}</td><td>${i.w}x${i.h}</td></tr>`)
        : html`<tr><td colspan="2" class="hint">None yet.</td></tr>`}</tbody></table></div></div>
    ${message("iMsg", msg)}
    ${closeRow(dlg, "iClose")}`);
  render();
  dlg.showModal();
}
