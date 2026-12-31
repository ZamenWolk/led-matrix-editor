// What the editor has to know about moving layers. The server does the moving (motion.py).

export const MAX_FPS = 25; // the display shows a picture for 40 ms at least
export const MODES = [["", "No"], ["scroll", "Scroll"], ["slide", "Slide"], ["bounce", "Bounce"]];
export const SCROLL_DIRECTIONS = [["left", "Left"], ["right", "Right"], ["up", "Up"], ["down", "Down"]];
export const BOUNCE_DIRECTIONS = [...SCROLL_DIRECTIONS, ["up-left", "Up left"], ["up-right", "Up right"], ["down-left", "Down left"], ["down-right", "Down right"]];

/** Pixels per step and ms per step, as motion.step_of() computes them. */
export function stepOf(speed, maxFps = MAX_FPS) {
  const pixels = Math.max(1, Math.ceil(speed / maxFps - 1e-9));
  return { pixels, ms: (1000 * pixels) / speed };
}

/** The settings of a newly chosen mode. `layer` gives the starting point, the size is the display's. */
export function defaultMotion(mode, layer, width, height) {
  const speed = layer.motion?.speed || 20;
  const x = layer.x || 0, y = layer.y || 0;
  switch (mode) {
    case "scroll": return { mode, speed, direction: "left" };
    case "slide": return { mode, speed, to_x: x + Math.round(width / 4), to_y: y };
    case "bounce": return { mode, speed, direction: "down-right", box: [0, 0, width, height] };
    default: return undefined;
  }
}

/** May this frame be more than one picture? (An image file is only known to be animated by the server.) */
export const mayAnimate = (frame) => frame.layers.some((l) => l.visible && (l.motion || (l.type === "image" && !l.still)));

/**
 * The pictures of a playlist in the order they are shown.
 * frames: what `animate_frame` returned for each frame; order: frame indices, repeat groups unrolled.
 * Returns [{frame, shot, ms, first}], `first` marking where a frame starts.
 */
export function timeline(clips, order) {
  const out = [];
  for (const frame of order) {
    const { shots, body, times } = clips[frame];
    const indices = [...shots.keys()];
    const played = times > 1 ? [...Array.from({ length: times }, () => indices.slice(0, body)).flat(), ...indices.slice(body)] : indices;
    played.forEach((shot, k) => out.push({ frame, shot, ms: shots[shot].ms, first: k === 0 }));
  }
  return out;
}
