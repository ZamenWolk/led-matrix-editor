// Markup and style of the panel.
import { SIDE_BY_SIDE } from "./util.js";
import { SHARED_CSS } from "./display.js";

export const PANEL_HTML = `
    <style>
      ${SHARED_CSS}
      :host { height:100%; background:var(--primary-background-color); }
      .app { display:flex; flex-direction:column; height:100vh; max-height:100%; }
      header { display:flex; align-items:center; gap:8px; padding:6px 12px; background:var(--app-header-background-color, var(--card-background-color)); border-bottom:1px solid var(--divider-color); flex-wrap:wrap; }
      header .title { font-size:20px; font-weight:500; margin-right:8px; }
      .grow { flex:1; }
      #status { font-size:13px; color:var(--secondary-text-color); max-width:34vw; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
      #status.err { color:var(--error-color,#c00); } #status.ok { color:var(--success-color,#2a8f2a); }
      main { flex:1; display:grid; grid-template-columns:178px minmax(0,1fr) 330px; min-height:0; }
      aside { overflow:auto; padding:8px; }
      #framesCol { border-right:1px solid var(--divider-color); display:flex; flex-direction:column; gap:6px; }
      #props { border-left:1px solid var(--divider-color); }
      .frame { border:2px solid transparent; border-radius:8px; padding:4px; cursor:pointer; background:var(--card-background-color); }
      .frame.sel { border-color:var(--primary-color); }
      .frame { position:relative; }
      .frame.inrange { background:color-mix(in srgb, var(--primary-color) 18%, var(--card-background-color)); }
      .frame.ingroup { border-left:5px solid var(--accent-color,#f60); border-radius:2px 8px 8px 2px; }
      .frame.ingroup.gfirst { border-top-left-radius:8px; } .frame.ingroup.glast { border-bottom-left-radius:8px; }
      .frame .rep { position:absolute; top:8px; right:8px; background:var(--accent-color,#f60); color:#fff; font-size:12px; font-weight:600; border-radius:10px; padding:0 7px; line-height:18px; }
      .frame.dragover { border-top-color:var(--accent-color,#f60); }
      .frame img { width:100%; display:block; border-radius:4px; background:#000; aspect-ratio:2/1; image-rendering:pixelated; }
      .frame .cap { font-size:12px; color:var(--secondary-text-color); display:flex; justify-content:space-between; padding:2px 2px 0; }
      #stage { overflow:auto; padding:10px 14px; display:flex; flex-direction:column; gap:8px; align-items:flex-start; }
      .toolbar { display:flex; flex-wrap:wrap; gap:6px; align-items:center; }
      .toolbar .sep { width:1px; align-self:stretch; background:var(--divider-color); margin:0 4px; }
      #cvBox { width:100%; }
      #cv { background:#000; border-radius:6px; box-shadow:0 1px 6px rgba(0,0,0,.4); touch-action:none; cursor:crosshair; max-width:100%; }
      .narrow-only, .short { display:none; }
      /* "-" / "+" around number fields, for touch (added by _bindSteppers); invisible on a desktop, where the field has its own spinner */
      .stepper { display:contents; }
      .stepper .st { display:none; }
      .swatches { display:flex; flex-wrap:wrap; gap:3px; max-width:340px; }
      .sw { width:18px; height:18px; border:1px solid var(--divider-color); border-radius:3px; cursor:pointer; padding:0; }
      input[type=color] { width:36px; height:30px; padding:1px; border:1px solid var(--divider-color); border-radius:6px; background:none; }
      .sec { border-bottom:1px solid var(--divider-color); padding:8px 0 10px; display:flex; flex-direction:column; gap:7px; }
      .sec h4 { margin:0; font-size:13px; text-transform:uppercase; letter-spacing:.05em; color:var(--secondary-text-color); font-weight:500; }
      .row { display:flex; gap:6px; align-items:center; flex-wrap:wrap; }
      .row label { font-size:12px; color:var(--secondary-text-color); display:flex; flex-direction:column; gap:2px; flex:1; min-width:60px; }
      .row label.inline { flex-direction:row; align-items:center; gap:5px; flex:0 0 auto; }
      .row input[type=number] { width:100%; }
      textarea { width:100%; min-height:70px; font-family:monospace; font-size:13px; resize:vertical; }
      .layer { display:flex; align-items:center; gap:4px; padding:3px 5px; border:1px solid var(--divider-color); border-radius:6px; cursor:pointer; background:var(--card-background-color); }
      .layer.sel { border-color:var(--primary-color); box-shadow:inset 0 0 0 1px var(--primary-color); }
      .layer .nm { flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:13px; }
      .layer.hidden .nm { opacity:.45; text-decoration:line-through; }
      .layer button { padding:1px 6px; font-size:12px; }
      .hint { font-size:12px; color:var(--secondary-text-color); }
      #tplout { font-family:monospace; font-size:12px; padding:5px 7px; border-radius:6px; background:var(--secondary-background-color); white-space:pre-wrap; word-break:break-word; }
      #tplout.err { color:var(--error-color,#c00); }
      .rc { display:flex; align-items:center; gap:6px; font-size:13px; } .rc .nm2 { flex:1; } .rc input[type=color] { width:34px; height:26px; }
      .chips { display:flex; flex-wrap:wrap; gap:4px; } .chips button { font-size:11px; padding:2px 6px; font-family:monospace; }
      dialog { border:1px solid var(--divider-color); border-radius:12px; background:var(--card-background-color); color:var(--primary-text-color); width:min(560px,92vw); }
      dialog::backdrop { background:rgba(0,0,0,.45); }
      #playDlg { width:min(1060px,96vw); padding:12px; }
      #gifDlg { width:min(680px,96vw); }
      #gifCv { display:block; width:100%; aspect-ratio:2/1; background:#000; border-radius:6px; }
      #gifDlg input[type=range] { width:100%; }
      #playCv { display:block; width:100%; max-height:70vh; object-fit:contain; background:#000; border-radius:6px; }
      #playSeek { display:block; width:100%; margin:6px 0; accent-color:var(--primary-color); }
      #playTime { min-width:52px; font-variant-numeric:tabular-nums; }
      table { width:100%; border-collapse:collapse; font-size:13px; } td, th { text-align:left; padding:3px 6px; border-bottom:1px solid var(--divider-color); }
      /* Tablets and phones: one column. The preview stays pinned at the top while the rest scrolls underneath,
         so what you edit is always in view. */
      @media (max-width:900px) {
        main { display:flex; flex-direction:column; overflow:auto; overscroll-behavior:contain; }
        main > *, #stage > * { flex:none; }
        #stage { display:contents; }
        #cvBox { order:0; position:sticky; top:0; z-index:5; overflow:auto; max-height:46vh; padding:6px 8px; background:var(--primary-background-color); border-bottom:1px solid var(--divider-color); }
        #cv { border-radius:4px; }
        #tools { order:1; padding:8px 8px 2px; }
        #swatches { order:2; padding:4px 8px; max-width:none; }
        #coord { order:3; padding:0 8px; }
        #stage > .hint:last-child { display:none; }
        #framesCol { order:4; border:0; border-top:1px solid var(--divider-color); }
        #props { order:5; border:0; border-top:1px solid var(--divider-color); overflow:visible; }
        aside { overflow:visible; }
        .frames-list { flex-direction:row !important; overflow-x:auto; padding-bottom:4px; }
        .frame { min-width:130px; }
        .narrow-only { display:inline-block; }
        #tools label.row:first-of-type { flex:1 1 100% !important; }
        #tools #brush { flex:1; width:auto !important; }
        dialog { max-height:90vh; overflow:auto; }
      }
      @media (max-width:700px), (max-height:500px) {
        /* compact header: the selects share the width, undo / redo and publish get short labels */
        header { gap:6px; padding:6px 8px; }
        header .title, #status:empty, header .grow { display:none; }
        #display, #plsel { order:1; flex:1 1 calc(50% - 40px); min-width:0; }
        header > button { order:2; }
        #plBtn { margin-right:auto; }
        #status { order:3; flex:0 1 140px; }
        .wide { display:none; } .short { display:inline; }
      }
      @media (max-width:700px) {
        #status { flex:1 0 100%; max-width:none; } /* its own row under the buttons */
      }
      /* Phone held sideways: the preview and tools stay pinned on the left, frames and properties scroll on the right. */
      @media ${SIDE_BY_SIDE} {
        main { display:grid; grid-template-columns:minmax(0,1.15fr) minmax(0,1fr); grid-template-rows:auto 1fr; overflow:auto; align-items:start; }
        #stage { display:flex; grid-column:1; grid-row:1 / span 2; position:sticky; top:0; max-height:calc(100vh - var(--hdr, 100px)); overflow:auto; padding:0; gap:0; }
        #cvBox { order:-1; position:static; max-height:none; border-bottom:0; }
        #tools, #swatches, #coord { order:initial; }
        #framesCol { grid-column:2; grid-row:1; order:initial; border-top:0; }
        #props { grid-column:2; grid-row:2; order:initial; border-top:0; }
        .frames-list { flex-wrap:nowrap; }
      }
      /* Touch: bigger targets, and 16px text in fields so iOS does not zoom the page when one is focused. */
      @media (max-width:900px), (pointer:coarse) {
        button, select, input[type=text], input[type=number] { min-height:40px; }
        input, select, textarea { font-size:16px; }
        button { padding:6px 12px; }
        input[type=color] { width:44px; height:40px; }
        input[type=checkbox] { width:22px; height:22px; }
        input[type=range] { height:32px; }
        .sw { width:30px; height:30px; }
        .swatches { gap:6px; }
        .layer { padding:4px 6px; }
        .layer button { min-height:34px; min-width:36px; padding:2px 8px; font-size:14px; }
        .chips button { min-height:32px; font-size:13px; }
        .rc input[type=color] { width:44px; height:36px; }
        #cv { cursor:default; }
        .stepper { display:flex; align-items:stretch; width:100%; }
        .stepper input[type=number] { flex:1 1 auto; width:auto; min-width:0; text-align:center; border-radius:0; padding-left:2px; padding-right:2px; -moz-appearance:textfield; }
        .stepper input[type=number]::-webkit-inner-spin-button, .stepper input[type=number]::-webkit-outer-spin-button { -webkit-appearance:none; margin:0; }
        .stepper .st { display:flex; align-items:center; justify-content:center; flex:0 0 38px; border:1px solid var(--divider-color); background:var(--secondary-background-color,#eee); font-size:22px; line-height:1; user-select:none; -webkit-user-select:none; cursor:pointer; touch-action:none; }
        .stepper .st:first-child { border-radius:6px 0 0 6px; border-right:0; }
        .stepper .st:last-child { border-radius:0 6px 6px 0; border-left:0; }
        .stepper .st:active { background:var(--primary-color); color:var(--text-primary-color,#fff); }
        .row label.hasst { min-width:128px; }
      }
    </style>
    <div class="app">
      <header>
        <ha-menu-button></ha-menu-button>
        <div class="title">LED Playlist</div>
        <select id="display"></select>
        <select id="plsel" title="Playlist (the display holds one playlist at a time)"></select>
        <button id="plBtn" title="Create, rename, duplicate or delete playlists">Playlists…</button>
        <span class="grow"></span>
        <span id="status"></span>
        <button id="undo" title="Undo (Ctrl+Z)"><span class="wide">Undo</span><span class="short">&#8630;</span></button>
        <button id="redo" title="Redo (Ctrl+Y)"><span class="wide">Redo</span><span class="short">&#8631;</span></button>
        <button id="play" title="Play the playlist with its real timings, unsaved edits included">&#9654;<span class="wide"> Preview</span></button>
        <button id="save">Save</button>
        <button id="publish" class="primary" title="Save, render and send to the display over MQTT"><span class="wide">Save &amp; publish</span><span class="short">Publish</span></button>
      </header>
      <main>
        <aside id="framesCol">
          <div id="frames" class="frames-list" style="display:flex;flex-direction:column;gap:6px"></div>
          <div class="row">
            <button id="addFrame" title="Add a frame after this one">+ Frame</button>
            <button id="dupFrame" title="Duplicate frame">Copy</button>
            <button id="delFrame" title="Delete frame (undo with Ctrl+Z)">Del</button>
          </div>
          <div class="row"><button id="frameUp" title="Move earlier">&uarr;</button><button id="frameDown" title="Move later">&darr;</button></div>
          <div class="row"><button id="gifBtn" title="Make frames from an animated GIF">Import GIF…</button></div>
          <div id="loopInfo" class="hint"></div>
        </aside>
        <section id="stage">
          <div class="toolbar" id="tools">
            <button data-tool="pencil" title="Pencil (P)">Pencil</button>
            <button data-tool="eraser" title="Eraser (E)">Eraser</button>
            <button data-tool="fill" title="Fill region (F)">Fill</button>
            <button data-tool="picker" title="Pick colour (I)">Pick</button>
            <button data-tool="move" title="Select / move text layers (V, arrows nudge)">Move text</button>
            <button data-tool="pan" class="narrow-only" title="Scroll a zoomed preview with one finger">Pan</button>
            <span class="sep"></span>
            <label class="row" style="gap:4px;flex:0;flex-wrap:nowrap;white-space:nowrap;align-items:center">Brush <input type="range" id="brush" min="1" max="32" step="1" value="1" style="width:110px"><input type="number" id="brushNum" min="1" max="32" step="1" value="1" style="width:58px"></label>
            <input type="color" id="color" value="#ffffff" title="Paint colour">
            <label class="row" style="gap:4px;flex:0;white-space:nowrap" title="Fill: region = what you see (all layers) instead of the active layer's own pixels"><input type="checkbox" id="fillAll"> fill all layers</label>
            <span class="sep"></span>
            <button id="ledToggle" title="Round LED look vs flat pixels">LED look</button>
            <button id="gridToggle" title="Pixel grid (flat mode)">Grid</button>
            <select id="zoom" title="Preview size"><option value="fit">Fit</option><option value="512">x4</option><option value="768">x6</option><option value="1024">x8</option><option value="1280">x10</option></select>
          </div>
          <div class="swatches" id="swatches"></div>
          <div id="cvBox"><canvas id="cv"></canvas></div>
          <div class="hint" id="coord">&nbsp;</div>
          <div class="hint">Preview is rendered by the server and quantised to RGB565, exactly what is sent to the panel.</div>
        </section>
        <aside id="props">
          <div class="sec" id="frameProps"></div>
          <div class="sec"><h4>Layers (top first)</h4><div id="layerList" style="display:flex;flex-direction:column;gap:4px"></div>
            <div class="row"><button id="addPixels">+ Pixels</button><button id="addText">+ Text</button><button id="addImage">+ Image</button><button id="addIcon" title="Material Design Icon (single colour)">+ Icon</button><button id="fontsBtn">Fonts…</button><button id="imagesBtn">Images…</button></div></div>
          <div class="sec" id="layerProps"></div>
        </aside>
      </main>
      <dialog id="fontDlg"></dialog>
      <dialog id="imgDlg"></dialog>
      <dialog id="plDlg"></dialog>
      <dialog id="playDlg"></dialog>
      <dialog id="gifDlg"></dialog>
      <datalist id="ents"></datalist>
    </div>`;
