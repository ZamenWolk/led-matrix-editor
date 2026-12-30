// Touch steppers around the number fields.
import { clamp } from "./util.js";

/** "-" / "+" buttons around every number field of the panel, so a value can be tweaked without the keyboard
 *  (which also shifts the preview). Hold to repeat, faster the longer you hold. Shown on touch / narrow screens only. */
export function bindSteppers(root) {
  const enhance = () => {
    root.querySelectorAll("input[type=number]:not([data-st]):not([id])").forEach((inp) => {
      inp.dataset.st = "1";
      const wrap = document.createElement("span");
      wrap.className = "stepper";
      const btn = (dir) => {
        const b = document.createElement("span");
        b.className = "st"; b.dataset.dir = dir; b.setAttribute("role", "button");
        b.setAttribute("aria-label", dir < 0 ? "Decrease" : "Increase");
        b.textContent = dir < 0 ? "\u2212" : "+";
        return b;
      };
      inp.replaceWith(wrap);
      wrap.append(btn(-1), inp, btn(1));
      inp.closest("label")?.classList.add("hasst");
    });
  };
  new MutationObserver(enhance).observe(root.querySelector(".app"), { childList: true, subtree: true });
  enhance();
  const nudge = (inp, dir, mult) => {
    const step = parseFloat(inp.step) || 1;
    const decimals = (String(step).split(".")[1] || "").length;
    const min = inp.min !== "" ? Number(inp.min) : -Infinity, max = inp.max !== "" ? Number(inp.max) : Infinity;
    let v = Number.isNaN(inp.valueAsNumber) ? (Number.isFinite(min) ? min : 0) : inp.valueAsNumber;
    v = clamp(v + dir * step * mult, min, max);
    inp.value = v.toFixed(decimals);
    inp.dispatchEvent(new Event("input", { bubbles: true }));
  };
  let timer = null;
  const stop = () => { clearTimeout(timer); timer = null; };
  root.addEventListener("pointerdown", (e) => {
    const b = e.target.closest?.(".st");
    if (!b) return;
    e.preventDefault();
    const inp = b.parentElement.querySelector("input");
    const dir = Number(b.dataset.dir);
    let ticks = 0;
    stop();
    nudge(inp, dir, 1);
    const loop = () => { ticks++; nudge(inp, dir, ticks > 30 ? 20 : ticks > 12 ? 5 : 1); timer = setTimeout(loop, 90); };
    timer = setTimeout(loop, 400);
  });
  for (const t of ["pointerup", "pointercancel"]) window.addEventListener(t, stop);
  // a tap inside a <label> would otherwise focus its field, and open the keyboard
  root.addEventListener("click", (e) => { if (e.target.closest?.(".st")) e.preventDefault(); });
}
