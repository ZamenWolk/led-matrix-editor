// The GIF import form.
import { html, live, nothing } from "../vendor/lit.js";
import { MAX_REPEAT } from "../playlist.js";
import { options } from "./fields.js";
import { closeRow } from "./dialog.js";

const animated = (images) => images.filter((i) => /\.(gif|webp|png)$/i.test(i.id));

export function gifView(ed, dlg, state, on) {
  const select = (k, label, list, current) => html`<label>${label}<select data-gif=${k} @input=${on.option}>${options(list, current)}</select></label>`;
  const num = (k, label, value, min, max) => html`<label>${label}<input type="number" data-gif=${k} min=${min} max=${max} step="1" value=${value} @input=${on.option}></label>`;
  const range = (k, label, value, min, max, off = false) => html`<label>${label}<input type="range" data-gif=${k} min=${min} max=${max} value=${value} ?disabled=${off} @input=${on.option}></label>`;
  const here = state.target === "here", stretch = state.fit === "stretch";
  return html`
    <h3 style="margin-top:0">Import GIF</h3>
    <div class="sec">
      <div class="row"><input type="file" id="gifFile" accept="image/gif,image/webp,image/png" @change=${on.upload}><select id="gifPath" style="flex:1" @change=${on.choose}><option value="">Choose a file…</option>${animated(ed.images).map((i) => html`<option value=${i.id} .selected=${live(i.id === state.path)}>${i.id} (${i.w}x${i.h})</option>`)}</select></div>
      <canvas id="gifCv" width="768" height="384"></canvas>
      <div id="gifInfo" class="hint" style=${state.tooBig ? "color:var(--error-color,#c00)" : nothing}>${state.info}</div>
    </div>
    <div class="sec"><h4>Framing</h4>
      <div class="row">${select("fit", "Fit", [["crop", "Crop to fill"], ["contain", "Whole picture, with borders"], ["stretch", "Stretch"]], "crop")}${select("resize", "Resize", [["smooth", "Smooth"], ["crisp", "Crisp (pixel art)"]], "smooth")}
        <label class="inline">Borders <input type="color" data-gif="background" value="#000000" @input=${on.option}></label></div>
      <div class="row">${range("focus_x", "Focus left to right", 50, 0, 100, stretch)}${range("focus_y", "Focus top to bottom", 50, 0, 100, stretch)}</div>
    </div>
    <div class="sec"><h4>Timing</h4>
      <div class="row">${num("first", "From frame", 1, 1, 2000)}${num("last", "To frame (0 = end)", 0, 0, 2000)}${num("every", "Keep every Nth", 1, 1, 50)}<label>Time per frame (ms)<input type="number" data-gif="frame_ms" min="40" step="10" placeholder="original" @input=${on.option}><span id="gifOrig">${state.original}</span></label></div>
    </div>
    <div class="sec"><h4>Colours</h4>
      <div class="row">${select("colors", "Colours (fewer = smaller)", [["0", "All"], ["64", "64"], ["32", "32"], ["16", "16"], ["8", "8"], ["4", "4"]], "0")}
        ${range("brightness", "Brightness", 100, 20, 200)}${range("contrast", "Contrast", 100, 20, 200)}${range("saturation", "Saturation", 100, 0, 200)}</div>
    </div>
    <div class="sec"><h4>Add to</h4>
      <div class="row">${select("target", "Where", [["new", "A new playlist"], ["here", `This playlist, after frame ${ed.frameIdx + 1}`]], "new")}
        <label id="gifNameBox" style=${here ? "flex:2;display:none" : "flex:2"}>Playlist name<input type="text" id="gifName" maxlength="60" placeholder="GIF"></label>
        <label id="gifTimesBox" style=${here ? nothing : "display:none"}>Play times<input type="number" id="gifTimes" min="1" max=${MAX_REPEAT} value="1"></label></div>
    </div>
    <div id="gifMsg" class="hint" style="color:var(--error-color,#c00)">${state.error}</div>
    ${closeRow(dlg, "gifClose", html`<button id="gifAdd" class="primary" ?disabled=${!state.ready} @click=${on.add}>Import</button>`)}`;
}
