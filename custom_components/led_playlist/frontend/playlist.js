// The playlist as data: frames, layers and repeat groups. No DOM here, so that node can test it (tests/js).

// Name of a duplicate: "X copy", then "X copy 2", "X copy 3"..., also when duplicating a copy.
export function copyName(name, taken) {
  const base = (name.replace(/( copy( \d+)?)+$/i, "") || name).slice(0, 50);
  let out = `${base} copy`;
  for (let n = 2; taken.includes(out); n++) out = `${base} copy ${n}`;
  return out;
}

// Repeat groups ("repeat signs"): consecutive frames played `times` in a row (2..255), then playback goes on.
// Wire flags (see encoding.py): bit 0 = frame starts a group, bit 1 = ends it, high byte = repeat count on the end frame.
export const MIN_REPEAT = 2, MAX_REPEAT = 255;
export const clampTimes = (times) => Math.max(MIN_REPEAT, Math.min(MAX_REPEAT, Math.round(times) || MIN_REPEAT));

export function spansFromFlags(frames) {
  const spans = []; let a = null;
  frames.forEach((f, i) => {
    const w = f.flags || 0;
    if (w & 1) a = i;
    if ((w & 2) && a !== null) { spans.push({ a, b: i, times: w >> 8 }); a = null; }
  });
  return spans;
}

/** A playlist's groups as frame index spans [{a, b, times, g}], in order. Invalid and overlapping ones are left out. */
export function groupSpans({ frames, groups = [] }) {
  const pos = new Map(frames.map((f, i) => [f.id, i]));
  const spans = [];
  for (const g of groups) {
    const a = pos.get(g.first), b = pos.get(g.last);
    if (a === undefined || b === undefined || a > b || !(g.times >= MIN_REPEAT)) continue;
    spans.push({ a, b, times: Math.min(MAX_REPEAT, Math.round(g.times)), g });
  }
  spans.sort((x, y) => x.a - y.a);
  const kept = [];
  for (const s of spans) if (!kept.length || s.a > kept[kept.length - 1].b) kept.push(s);
  return kept;
}

/** Drop the groups that stopped making sense: a frame was deleted or moved out of order, or two overlap. */
export function fixGroups(playlist) {
  playlist.groups = groupSpans(playlist).map((s) => s.g);
}

/** Remove the frame at `index`. A group follows its remaining frames; one without any disappears. */
export function removeFrame(playlist, index) {
  const { frames } = playlist, gone = frames[index].id;
  for (const g of playlist.groups || []) {
    if (g.first === gone && g.last === gone) g.times = 0;
    else if (g.first === gone) g.first = frames[index + 1].id;
    else if (g.last === gone) g.last = frames[index - 1].id;
  }
  frames.splice(index, 1);
  fixGroups(playlist);
}

export function moveFrame(playlist, from, to) {
  const [frame] = playlist.frames.splice(from, 1);
  playlist.frames.splice(to, 0, frame);
  fixGroups(playlist);
}

// Frame indices in the order one pass of the playlist shows them. spans: [{a, b, times}], sorted, no overlap.
export function playOrder(n, spans) {
  const order = []; let i = 0;
  for (const g of spans) {
    while (i < g.a) order.push(i++);
    for (let k = 0; k < g.times; k++) for (let j = g.a; j <= g.b; j++) order.push(j);
    i = g.b + 1;
  }
  while (i < n) order.push(i++);
  return order;
}

/** A layer as the "+" buttons create it. `png` is the empty picture of a pixel layer. */
export function newLayer(type, { id, width, png }) {
  const base = { id, type, visible: true };
  switch (type) {
    case "pixels": return { ...base, name: "Pixels", png };
    case "icon": return { ...base, name: "Icon", icon: "mdi:weather-sunny", fallback: "mdi:help-circle-outline", size: 16, color: "#ffffff", x: 0, y: 0, antialias: true };
    case "image": return { ...base, name: "Image", path: "weather/sunny.png", fallback: "", x: 0, y: 0, fit: "scale", scale: 1, w: 32, h: 32, resize: "crisp", tolerance: 40, recolor: {} };
    case "text": return { ...base, name: "Text", text: "Hello", font: "", size: 12, color: "#ffffff", x: 0, y: 0, w: width, h: 0, align: "left", valign: "top", antialias: false, wrap: true, line_spacing: 0, fallback: "--" };
    default: throw new Error(`unknown layer type ${type}`);
  }
}

/** A picture bigger than the display (a photo) is fitted inside it, instead of showing its top-left corner. */
export function fitToDisplay(layer, picture, width, height) {
  if (!picture || layer.fit !== "scale" || layer.scale !== 1 || (picture.w <= width && picture.h <= height)) return;
  if (picture.w / picture.h > width / height) Object.assign(layer, { fit: "width", w: width });
  else Object.assign(layer, { fit: "height", h: height });
  layer.resize = "smooth";
}
