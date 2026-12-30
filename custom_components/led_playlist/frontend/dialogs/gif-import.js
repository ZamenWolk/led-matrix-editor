// What "Import" does with the converted frames.
import { clamp } from "../util.js";
import { MIN_REPEAT, MAX_REPEAT } from "../playlist.js";

/** Add imported frames after the current one, as one undo step; more than once makes them a repeat group. */
export function insertFrames(ed, frames, times) {
  const list = ed.playlist.frames;
  if (list.length + frames.length > 256) throw new Error(`A playlist takes 256 frames, this would make ${list.length + frames.length}`);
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

export async function newPlaylistFrom(ed, name, frames) {
  if (ed.dirty && !(await ed.save())) throw new Error("Could not save the open playlist first");
  const made = await ed.ws("playlist_create", { entry_id: ed.entryId, name });
  await ed.ws("save", { entry_id: ed.entryId, playlist_id: made.playlist_id, playlist: { version: 1, frames, groups: [] } });
  await ed.loadEntry(ed.entryId, made.playlist_id);
  ed.status(`Created "${made.playlist_name}" with ${frames.length} frame(s). Save & publish to show it.`, "ok");
}
