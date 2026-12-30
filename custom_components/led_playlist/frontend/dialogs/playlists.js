// Create, rename, duplicate and delete playlists.
import { esc, errText } from "../util.js";
import { copyName } from "../playlist.js";

export function openPlaylists(ed) {
  const dlg = ed.$("plDlg");
  let armed = null; // playlist id whose Delete button is waiting for a second click
  const render = (msg = "", err = false) => {
    dlg.innerHTML = `
      <h3 style="margin-top:0">Playlists</h3>
      <div class="hint">The display holds one playlist at a time. <b>Save &amp; publish</b> sends the open playlist and replaces what is on the display.
        The card and the automatic resend follow the playlist that is on the display. Automations can switch with
        <code>led_playlist.publish</code> and <code>playlist: "${esc(ed.playlists[0]?.name || "Name")}"</code>.</div>
      <div class="sec"><h4>Your playlists (${ed.playlists.length})</h4>
        ${ed.playlists.map((p) => `
          <div class="row" data-id="${esc(p.id)}" style="align-items:center;flex-wrap:nowrap">
            <input type="text" data-pl="name" value="${esc(p.name)}" maxlength="60" style="flex:0 0 190px;width:190px" title="Edit to rename">
            <span class="hint" style="flex:1;white-space:nowrap">${p.frames} frame(s)${p.active ? ", on display" : ""}${p.id === ed.playlistId ? ", open" : ""}</span>
            <button data-pl="open" ${p.id === ed.playlistId ? "disabled" : ""}>Open</button>
            <button data-pl="dup">Duplicate</button>
            <button data-pl="del" ${ed.playlists.length < 2 ? "disabled" : ""}>${armed === p.id ? "Really delete?" : "Delete"}</button>
          </div>`).join("")}
      </div>
      <div class="sec"><h4>New playlist</h4>
        <div class="row"><input type="text" id="plNew" placeholder="Night" maxlength="60" style="flex:3"><button class="primary" id="plAdd">Create empty</button></div>
      </div>
      <div id="plMsg" class="hint" style="${err ? "color:var(--error-color,#c00)" : ""}">${esc(msg)}</div>
      <div class="row" style="justify-content:flex-end"><button id="plClose">Close</button></div>`;
    dlg.querySelector("#plClose").onclick = () => dlg.close();
    const apply = async (r, m) => { // r: a library result
      ed.playlists = r.playlists;
      ed.renderPlaylistSelect();
      render(m);
    };
    const run = async (fn) => { try { await fn(); } catch (e) { armed = null; render(errText(e), true); } };
    dlg.querySelector("#plAdd").onclick = () => run(async () => {
      const name = dlg.querySelector("#plNew").value.trim();
      if (!name) return render("Give the playlist a name", true);
      if (ed.dirty && !(await ed.save())) return render("Could not save the open playlist first", true);
      const r = await ed.ws("playlist_create", { entry_id: ed.entryId, name });
      dlg.close();
      await ed.loadEntry(ed.entryId, r.playlist_id);
      ed.status(`Created "${r.playlist_name}"`, "ok");
    });
    dlg.querySelectorAll("[data-pl]").forEach((el) => {
      const id = el.closest("[data-id]")?.dataset.id;
      const act = el.dataset.pl;
      if (act === "name") {
        el.onchange = () => run(async () => {
          const r = await ed.ws("playlist_rename", { entry_id: ed.entryId, playlist_id: id, name: el.value });
          await apply(r, `Renamed to "${r.playlist_name}"`);
        });
      } else if (act === "open") {
        el.onclick = () => run(async () => { dlg.close(); await ed.switchPlaylist(id); });
      } else if (act === "dup") {
        el.onclick = () => run(async () => {
          if (ed.dirty && !(await ed.save())) return render("Could not save the open playlist first", true);
          const src = ed.playlists.find((x) => x.id === id);
          const r = await ed.ws("playlist_create", { entry_id: ed.entryId, name: copyName(src?.name || "Playlist", ed.playlists.map((p) => p.name)), copy_from: id });
          dlg.close();
          await ed.loadEntry(ed.entryId, r.playlist_id);
          ed.status(`Created "${r.playlist_name}"`, "ok");
        });
      } else if (act === "del") {
        el.onclick = () => run(async () => {
          if (armed !== id) { armed = id; render("Click Delete again to confirm. This cannot be undone."); setTimeout(() => { if (armed === id) { armed = null; if (dlg.open) render(); } }, 4000); return; }
          armed = null;
          const wasActive = ed.playlists.find((x) => x.id === id)?.active;
          const wasOpen = id === ed.playlistId;
          const r = await ed.ws("playlist_delete", { entry_id: ed.entryId, playlist_id: id });
          if (wasOpen) { dlg.close(); await ed.loadEntry(ed.entryId, r.playlist_id); }
          else await apply(r, "Deleted");
          if (wasActive) ed.status("Deleted. The display keeps showing it until you publish another playlist.", "ok");
        });
      }
    });
  };
  render();
  dlg.showModal();
}
