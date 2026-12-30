// Image files go over plain HTTP: the websocket cannot carry a phone photo.

/** Store `file` as `name` in the images folder; resolves to the server's answer ({images}). */
export async function uploadImage(ed, name, file) {
  const r = await ed.hassFetch(`/api/led_playlist/image_upload/${encodeURIComponent(ed.entryId)}?name=${encodeURIComponent(name)}`, { method: "POST", body: file });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.message || `Upload failed (HTTP ${r.status})`);
  return body;
}
