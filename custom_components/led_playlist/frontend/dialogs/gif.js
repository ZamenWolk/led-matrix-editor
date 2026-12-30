// Import an animated picture as frames.
import { loadImage, errText } from "../util.js";
import { paintDisplay } from "../display.js";
import { dialogRenderer } from "../views/dialog.js";
import { gifView } from "../views/gif-form.js";
import { uploadImage } from "../upload.js";
import { insertFrames, newPlaylistFrom } from "./gif-import.js";

export function openGif(ed) {
  const dlg = ed.$("gifDlg");
  const q = (id) => dlg.querySelector("#" + id);
  // what the form shows besides what was typed into it
  const state = { path: "", target: "new", fit: "crop", info: "Upload a GIF, or choose one already in the images folder.", tooBig: false, original: "\u00a0", error: "", ready: false };
  const show = (changes) => { Object.assign(state, changes); render(); };
  let result = null, debounce = 0, animation = 0, sequence = 0; // sequence: answers to an older choice of options are dropped
  dlg.addEventListener("close", () => { clearTimeout(debounce); clearTimeout(animation); sequence++; }, { once: true });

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
  const describe = ({ source, stats }) => {
    const [lo, hi] = source.frame_ms;
    return {
      original: `Original: ${lo === hi ? lo : `${lo} to ${hi}`} ms. Empty keeps it.`,
      tooBig: !stats.fits_flash,
      info: `Source: ${source.width}x${source.height}, ${source.frames} frame(s), ${(source.duration_ms / 1000).toFixed(2)} s. ` +
        `Result: ${stats.frames} frame(s), ${(stats.duration_ms / 1000).toFixed(2)} s, ${(stats.bytes / 1024).toFixed(0)} KB to send` +
        (stats.fits_flash ? "." : `. Too big for the display's flash (${(stats.flash_limit / 1024).toFixed(0)} KB): it would be lost on reboot.`),
    };
  };
  const convert = () => {
    clearTimeout(debounce);
    clearTimeout(animation);
    const path = state.path;
    const seq = ++sequence;
    result = null;
    show({ ready: false, ...(path ? { info: "Converting…" } : {}) });
    if (!path) return;
    debounce = setTimeout(async () => {
      const options = {};
      dlg.querySelectorAll("[data-gif]").forEach((el) => { if (el.dataset.gif !== "target" && el.value !== "") options[el.dataset.gif] = el.value; });
      try {
        const r = await ed.ws("import_animation", { entry_id: ed.entryId, path, options });
        if (seq !== sequence) return;
        result = r;
        show({ error: "", ready: true, ...describe(r) });
        animate();
      } catch (e) { if (seq === sequence) show({ info: "", error: errText(e) }); }
    }, 250);
  };
  const choose = (path) => {
    show({ path, error: "" });
    if (path) q("gifName").value = path.split("/").pop().replace(/\.[^.]+$/, "").slice(0, 60);
    convert();
  };

  const actions = {
    option: (e) => {
      const key = e.target.dataset.gif;
      if (key === "fit" || key === "target") show({ [key]: e.target.value });
      if (key !== "target") convert();
    },
    choose: (e) => choose(e.target.value),
    upload: async (e) => {
      const f = e.target.files[0];
      if (!f) return;
      if (f.size > 15_000_000) return show({ error: `That file is ${(f.size / 1e6).toFixed(1)} MB, the limit is 15 MB` });
      const name = "gif/" + f.name.replace(/[^A-Za-z0-9 ()._-]/g, "_").replace(/\.{2,}/g, ".").replace(/^[^A-Za-z0-9(]+/, "");
      show({ error: "", info: "Uploading…" });
      try {
        ed.setImages((await uploadImage(ed, name, f)).images);
        choose(name);
      } catch (err) { show({ info: "", error: errText(err) }); }
    },
    add: async () => {
      if (!result) return;
      show({ ready: false });
      try {
        if (state.target === "here") insertFrames(ed, result.frames, Number(q("gifTimes").value) || 1);
        else await newPlaylistFrom(ed, q("gifName").value.trim() || "GIF", result.frames);
        dlg.close();
      } catch (e) { show({ error: errText(e), ready: true }); }
    },
  };

  const render = dialogRenderer(dlg, () => gifView(ed, dlg, state, actions));
  render();
  dlg.showModal();
}
