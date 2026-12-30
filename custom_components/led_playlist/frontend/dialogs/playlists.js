// Create, rename, duplicate and delete playlists.
import { html, live, repeat } from "../vendor/lit.js";
import { errText } from "../util.js";
import { copyName } from "../playlist.js";
import { closeRow, dialogRenderer, message } from "../views/dialog.js";

export function openPlaylists(ed) {
  const dlg = ed.$("plDlg");
  let armed = null; // playlist id whose Delete button is waiting for a second click
  let msg = { text: "" };
  const say = (text = "", error = false) => { msg = { text, error }; render(); };
  const run = async (fn) => { try { await fn(); } catch (e) { armed = null; say(errText(e), true); } };
  const apply = (r, text) => { ed.playlists = r.playlists; ed.renderPlaylistSelect(); say(text); }; // r: a library result
  const savedOpenOne = async () => {
    if (!ed.dirty || (await ed.save())) return true;
    say("Could not save the open playlist first", true);
    return false;
  };
  const openCreated = async (r) => {
    dlg.close();
    await ed.loadEntry(ed.entryId, r.playlist_id);
    ed.status(`Created "${r.playlist_name}"`, "ok");
  };

  const add = () => run(async () => {
    const name = dlg.querySelector("#plNew").value.trim();
    if (!name) return say("Give the playlist a name", true);
    if (await savedOpenOne()) await openCreated(await ed.ws("playlist_create", { entry_id: ed.entryId, name }));
  });
  const rename = (id, name) => run(async () => {
    const r = await ed.ws("playlist_rename", { entry_id: ed.entryId, playlist_id: id, name });
    apply(r, `Renamed to "${r.playlist_name}"`);
  });
  const open = (id) => run(async () => { dlg.close(); await ed.switchPlaylist(id); });
  const duplicate = (p) => run(async () => {
    if (!(await savedOpenOne())) return;
    const name = copyName(p.name, ed.playlists.map((x) => x.name));
    await openCreated(await ed.ws("playlist_create", { entry_id: ed.entryId, name, copy_from: p.id }));
  });
  const arm = (id) => {
    armed = id;
    say("Click Delete again to confirm. This cannot be undone.");
    setTimeout(() => { if (armed === id) { armed = null; if (dlg.open) say(); } }, 4000);
  };
  const remove = (p) => run(async () => {
    if (armed !== p.id) return arm(p.id);
    armed = null;
    const wasOpen = p.id === ed.playlistId;
    const r = await ed.ws("playlist_delete", { entry_id: ed.entryId, playlist_id: p.id });
    if (wasOpen) { dlg.close(); await ed.loadEntry(ed.entryId, r.playlist_id); }
    else apply(r, "Deleted");
    if (p.active) ed.status("Deleted. The display keeps showing it until you publish another playlist.", "ok");
  });

  const row = (p) => html`
    <div class="row" data-id=${p.id} style="align-items:center;flex-wrap:nowrap">
      <input type="text" data-pl="name" .value=${live(p.name)} maxlength="60" style="flex:0 0 190px;width:190px" title="Edit to rename" @change=${(e) => rename(p.id, e.target.value)}>
      <span class="hint" style="flex:1;white-space:nowrap">${p.frames} frame(s)${p.active ? ", on display" : ""}${p.id === ed.playlistId ? ", open" : ""}</span>
      <button data-pl="open" ?disabled=${p.id === ed.playlistId} @click=${() => open(p.id)}>Open</button>
      <button data-pl="dup" @click=${() => duplicate(p)}>Duplicate</button>
      <button data-pl="del" ?disabled=${ed.playlists.length < 2} @click=${() => remove(p)}>${armed === p.id ? "Really delete?" : "Delete"}</button>
    </div>`;
  const render = dialogRenderer(dlg, () => html`
    <h3 style="margin-top:0">Playlists</h3>
    <div class="hint">The display holds one playlist at a time. <b>Save &amp; publish</b> sends the open playlist and replaces what is on the display.
      The card and the automatic resend follow the playlist that is on the display. Automations can switch with
      <code>led_playlist.publish</code> and <code>playlist: "${ed.playlists[0]?.name || "Name"}"</code>.</div>
    <div class="sec"><h4>Your playlists (${ed.playlists.length})</h4>
      ${repeat(ed.playlists, (p) => p.id, row)}
    </div>
    <div class="sec"><h4>New playlist</h4>
      <div class="row"><input type="text" id="plNew" placeholder="Night" maxlength="60" style="flex:3"><button class="primary" id="plAdd" @click=${add}>Create empty</button></div>
    </div>
    ${message("plMsg", msg)}
    ${closeRow(dlg, "plClose")}`);
  render();
  dlg.showModal();
}
