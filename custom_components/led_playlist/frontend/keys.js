// Keyboard shortcuts of the panel.

export function handleKey(ed, e) {
  if (ed.$("playDlg").open) { // the player owns the keyboard: no shortcut may edit what is behind it
    const act = { " ": "toggle", ArrowLeft: "prev", ArrowRight: "next" }[e.key];
    if (act && !(e.key === " " && e.composedPath()[0]?.tagName === "BUTTON")) { e.preventDefault(); ed.player?.[act](); }
    return;
  }
  const path = e.composedPath();
  const typing = path.some((n) => n.tagName === "INPUT" || n.tagName === "TEXTAREA" || n.tagName === "SELECT");
  if ((e.ctrlKey || e.metaKey) && !typing) {
    if (e.key === "z" && !e.shiftKey) { e.preventDefault(); ed.undo(); }
    else if (e.key === "y" || (e.key === "z" && e.shiftKey)) { e.preventDefault(); ed.redo(); }
    else if (e.key === "s") { e.preventDefault(); ed.save(); }
    return;
  }
  if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  const tools = { p: "pencil", e: "eraser", f: "fill", i: "picker", v: "move" };
  if (tools[e.key.toLowerCase()]) return ed.setTool(tools[e.key.toLowerCase()]);
  const l = ed.layer;
  const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
  if (d && l && (l.type === "text" || l.type === "image" || l.type === "icon")) {
    e.preventDefault();
    const s = e.shiftKey ? 8 : 1;
    ed.mutate(`nudge:${l.id}`, () => { l.x += d[0] * s; l.y += d[1] * s; });
    ed.syncXY(l);
  }
}
