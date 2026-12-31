// Keyboard shortcuts of the panel.

const TOOLS = { p: "pencil", e: "eraser", f: "fill", i: "picker", v: "move" };
const ARROWS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
const PLAYER = { " ": "toggle", ArrowLeft: "prev", ArrowRight: "next", ",": "stepBack", ".": "stepOn" };
const MOVABLE = ["text", "image", "icon"];

export function handleKey(ed, e) {
  if (ed.$("playDlg").open) return playerKey(ed, e); // the player owns the keyboard: no shortcut may edit what is behind it
  if (e.composedPath().some((n) => ["INPUT", "TEXTAREA", "SELECT"].includes(n.tagName))) return;
  if (e.ctrlKey || e.metaKey) return command(ed, e);
  if (e.altKey) return;
  const tool = TOOLS[e.key.toLowerCase()];
  if (tool) return ed.setTool(tool);
  if (ARROWS[e.key]) nudge(ed, e, ARROWS[e.key]);
}

function playerKey(ed, e) {
  const action = PLAYER[e.key];
  // Space on a focused button already presses it
  if (!action || (e.key === " " && e.composedPath()[0]?.tagName === "BUTTON")) return;
  e.preventDefault();
  ed.player?.[action]();
}

function command(ed, e) {
  const key = e.key.toLowerCase(); // with Shift held, the key of Ctrl+Shift+Z is "Z"
  const run = key === "z" ? (e.shiftKey ? () => ed.redo() : () => ed.undo()) : { y: () => ed.redo(), s: () => ed.save() }[key];
  if (!run) return;
  e.preventDefault();
  run();
}

/** Arrow keys move the selected layer by 1 pixel, with Shift by 8. */
function nudge(ed, e, [dx, dy]) {
  const l = ed.layer;
  if (!l || !MOVABLE.includes(l.type)) return;
  e.preventDefault();
  const step = e.shiftKey ? 8 : 1;
  ed.mutate(`nudge:${l.id}`, () => { l.x += dx * step; l.y += dy * step; });
  ed.render();
}
