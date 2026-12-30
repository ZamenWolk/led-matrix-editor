// Import an animated picture as frames.
import { esc, clamp, MIN_REPEAT, loadImage, errText, MAX_REPEAT } from "../util.js";
import { paintDisplay } from "../display.js";

export function openGif(ed) {
  const dlg = ed.$("gifDlg");
  const animated = () => ed.images.filter((i) => /\.(gif|webp|png)$/i.test(i.id));
  const files = (cur) => `<option value="">Choose a file…</option>` + animated().map((i) => `<option value="${esc(i.id)}" ${i.id === cur ? "selected" : ""}>${esc(i.id)} (${i.w}x${i.h})</option>`).join("");
  const sel = (k, label, list, cur) => `<label>${label}<select data-gif="${k}">${list.map(([v, n]) => `<option value="${v}" ${v === cur ? "selected" : ""}>${n}</option>`).join("")}</select></label>`;
  const num = (k, label, value, min, max, step = 1) => `<label>${label}<input type="number" data-gif="${k}" min="${min}" max="${max}" step="${step}" value="${value}"></label>`;
  const range = (k, label, value, min, max) => `<label>${label}<input type="range" data-gif="${k}" min="${min}" max="${max}" value="${value}"></label>`;
  dlg.innerHTML = `
    <h3 style="margin-top:0">Import GIF</h3>
    <div class="sec">
      <div class="row"><input type="file" id="gifFile" accept="image/gif,image/webp,image/png"><select id="gifPath" style="flex:1">${files()}</select></div>
      <canvas id="gifCv" width="768" height="384"></canvas>
      <div id="gifInfo" class="hint">Upload a GIF, or choose one already in the images folder.</div>
    </div>
    <div class="sec"><h4>Framing</h4>
      <div class="row">${sel("fit", "Fit", [["crop", "Crop to fill"], ["contain", "Whole picture, with borders"], ["stretch", "Stretch"]], "crop")}${sel("resize", "Resize", [["smooth", "Smooth"], ["crisp", "Crisp (pixel art)"]], "smooth")}
        <label class="inline">Borders <input type="color" data-gif="background" value="#000000"></label></div>
      <div class="row">${range("focus_x", "Focus left to right", 50, 0, 100)}${range("focus_y", "Focus top to bottom", 50, 0, 100)}</div>
    </div>
    <div class="sec"><h4>Timing</h4>
      <div class="row">${num("first", "From frame", 1, 1, 2000)}${num("last", "To frame (0 = end)", 0, 0, 2000)}${num("every", "Keep every Nth", 1, 1, 50)}<label>Time per frame (ms)<input type="number" data-gif="frame_ms" min="40" step="10" placeholder="original"><span id="gifOrig">&nbsp;</span></label></div>
    </div>
    <div class="sec"><h4>Colours</h4>
      <div class="row">${sel("colors", "Colours (fewer = smaller)", [["0", "All"], ["64", "64"], ["32", "32"], ["16", "16"], ["8", "8"], ["4", "4"]], "0")}
        ${range("brightness", "Brightness", 100, 20, 200)}${range("contrast", "Contrast", 100, 20, 200)}${range("saturation", "Saturation", 100, 0, 200)}</div>
    </div>
    <div class="sec"><h4>Add to</h4>
      <div class="row">${sel("target", "Where", [["new", "A new playlist"], ["here", `This playlist, after frame ${ed.frameIdx + 1}`]], "new")}
        <label id="gifNameBox" style="flex:2">Playlist name<input type="text" id="gifName" maxlength="60" placeholder="GIF"></label>
        <label id="gifTimesBox" style="display:none">Play times<input type="number" id="gifTimes" min="1" max="${MAX_REPEAT}" value="1"></label></div>
    </div>
    <div id="gifMsg" class="hint" style="color:var(--error-color,#c00)"></div>
    <div class="row" style="justify-content:flex-end"><button id="gifClose">Close</button><button id="gifAdd" class="primary" disabled>Import</button></div>`;
  const q = (id) => dlg.querySelector("#" + id);
  const opt = (k) => dlg.querySelector(`[data-gif="${k}"]`);
  let result = null, debounce = 0, animation = 0, sequence = 0; // sequence: answers to an older choice of options are dropped
  dlg.addEventListener("close", () => { clearTimeout(debounce); clearTimeout(animation); sequence++; }, { once: true });
  const say = (m) => (q("gifMsg").textContent = m);
  const animate = () => {
    clearTimeout(animation);
    let i = 0;
    const shots = result.frames.map((f) => loadImage(f.layers[0].png));
    const seq = sequence;
    const step = async () => {
      const at = i++ % shots.length;
      const im = await shots[at];
      if (seq !== sequence || !result) return;
      const src = document.createElement("canvas"); src.width = ed.w; src.height = ed.h;
      src.getContext("2d", { willReadFrequently: true }).drawImage(im, 0, 0);
      paintDisplay(q("gifCv"), src, ed.w, ed.h, { led: ed.led, scale: 6 });
      animation = setTimeout(step, result.frames[at].duration_ms);
    };
    step();
  };
  const convert = () => {
    clearTimeout(debounce);
    const path = q("gifPath").value;
    const seq = ++sequence;
    clearTimeout(animation);
    result = null; q("gifAdd").disabled = true;
    if (!path) return;
    q("gifInfo").textContent = "Converting…";
    debounce = setTimeout(async () => {
      const options = {};
      dlg.querySelectorAll("[data-gif]").forEach((el) => { if (el.dataset.gif !== "target" && el.value !== "") options[el.dataset.gif] = el.value; });
      try {
        const r = await ed.ws("import_animation", { entry_id: ed.entryId, path, options });
        if (seq !== sequence) return;
        result = r; say(""); q("gifAdd").disabled = false;
        const [lo, hi] = r.source.frame_ms;
        q("gifOrig").textContent = `Original: ${lo === hi ? lo : `${lo} to ${hi}`} ms. Empty keeps it.`;
        const s = r.stats;
        q("gifInfo").textContent = `Source: ${r.source.width}x${r.source.height}, ${r.source.frames} frame(s), ${(r.source.duration_ms / 1000).toFixed(2)} s. ` +
          `Result: ${s.frames} frame(s), ${(s.duration_ms / 1000).toFixed(2)} s, ${(s.bytes / 1024).toFixed(0)} KB to send` +
          (s.fits_flash ? "." : `. Too big for the display's flash (${(s.flash_limit / 1024).toFixed(0)} KB): it would be lost on reboot.`);
        q("gifInfo").style.color = s.fits_flash ? "" : "var(--error-color,#c00)";
        animate();
      } catch (e) { if (seq === sequence) { q("gifInfo").textContent = ""; say(errText(e)); } }
    }, 250);
  };
  const sync = () => {
    const stretch = opt("fit").value === "stretch", here = opt("target").value === "here";
    opt("focus_x").disabled = opt("focus_y").disabled = stretch;
    q("gifNameBox").style.display = here ? "none" : "";
    q("gifTimesBox").style.display = here ? "" : "none";
  };
  dlg.querySelectorAll("[data-gif]").forEach((el) => el.addEventListener("input", () => { sync(); if (el.dataset.gif !== "target") convert(); }));
  const nameAfter = (path) => { if (path) q("gifName").value = path.split("/").pop().replace(/\.[^.]+$/, "").slice(0, 60); };
  q("gifPath").onchange = (e) => { nameAfter(e.target.value); say(""); convert(); };
  q("gifFile").onchange = async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    if (f.size > 15_000_000) return say(`That file is ${(f.size / 1e6).toFixed(1)} MB, the limit is 15 MB`);
    const name = "gif/" + f.name.replace(/[^A-Za-z0-9 ()._-]/g, "_").replace(/\.{2,}/g, ".").replace(/^[^A-Za-z0-9(]+/, "");
    say(""); q("gifInfo").textContent = "Uploading…";
    try {
      const r = await ed.hassFetch(`/api/led_playlist/image_upload/${encodeURIComponent(ed.entryId)}?name=${encodeURIComponent(name)}`, { method: "POST", body: f });
      const body = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(body.message || `Upload failed (HTTP ${r.status})`);
      ed.images = body.images;
      ed.palettes.clear();
      ed.renderLayerProps();
      q("gifPath").innerHTML = files(name);
      nameAfter(name);
      convert();
    } catch (err) { q("gifInfo").textContent = ""; say(errText(err)); }
  };
  q("gifClose").onclick = () => dlg.close();
  q("gifAdd").onclick = async () => {
    if (!result) return;
    q("gifAdd").disabled = true;
    try {
      if (opt("target").value === "here") insertFrames(ed, result.frames, Number(q("gifTimes").value) || 1);
      else await newPlaylistFrom(ed, q("gifName").value.trim() || "GIF", result.frames);
      dlg.close();
    } catch (e) { say(errText(e)); q("gifAdd").disabled = false; }
  };
  sync();
  dlg.showModal();
}

/** Add imported frames after the current one, as one undo step; more than once makes them a repeat group. */
function insertFrames(ed, frames, times) {
  const list = ed.playlist.frames;
  if (list.length + frames.length > 256) throw new Error(`A playlist takes 256 frames, ed would make ${list.length + frames.length}`);
  ed.syncPixels();
  if (JSON.stringify(ed.playlist).length + JSON.stringify(frames).length > 3_500_000) throw new Error("Too much picture data for one playlist: put the GIF in a new one");
  if (times > 1 && ed.spans().some((s) => ed.frameIdx >= s.a && ed.frameIdx < s.b)) throw new Error("Those frames would land inside a repeat group: set Play times to 1, or pick another frame");
  ed.pushUndo();
  list.splice(ed.frameIdx + 1, 0, ...frames);
  if (times > 1) ed.groups().push({ first: frames[0].id, last: frames[frames.length - 1].id, times: clamp(times, MIN_REPEAT, MAX_REPEAT) });
  ed.fixGroups();
  for (const f of frames) ed.renders.set(f.id, { png: f.layers[0].png });
  ed.setDirty(true);
  ed.selectFrame(ed.frameIdx + 1);
  ed.status(`Added ${frames.length} frame(s). Undo with Ctrl+Z.`, "ok");
}

async function newPlaylistFrom(ed, name, frames) {
  if (ed.dirty && !(await ed.save())) throw new Error("Could not save the open playlist first");
  const made = await ed.ws("playlist_create", { entry_id: ed.entryId, name });
  await ed.ws("save", { entry_id: ed.entryId, playlist_id: made.playlist_id, playlist: { version: 1, frames, groups: [] } });
  await ed.loadEntry(ed.entryId, made.playlist_id);
  ed.status(`Created "${made.playlist_name}" with ${frames.length} frame(s). Save & publish to show it.`, "ok");
}
