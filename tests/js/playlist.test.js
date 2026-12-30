import assert from "node:assert/strict";
import { test } from "node:test";
import { clampTimes, copyName, fitToDisplay, groupSpans, moveFrame, newLayer, playOrder, removeFrame, spansFromFlags } from "../../custom_components/led_playlist/frontend/playlist.js";

const playlist = (ids, groups = []) => ({ frames: ids.split("").map((id) => ({ id })), groups });
const ids = (p) => p.frames.map((f) => f.id).join("");
const group = (first, last, times = 2) => ({ first, last, times });

test("copies are numbered, also copies of copies", () => {
  assert.equal(copyName("Frame 1", []), "Frame 1 copy");
  assert.equal(copyName("Frame 1 copy", ["Frame 1 copy"]), "Frame 1 copy 2");
  assert.equal(copyName("Frame 1 copy copy copy", []), "Frame 1 copy");
});

test("groups that overlap, run backwards or name a missing frame are ignored", () => {
  const p = playlist("abcde", [group("c", "d"), group("a", "b"), group("b", "c"), group("e", "a"), group("x", "e")]);
  assert.deepEqual(groupSpans(p).map(({ a, b }) => [a, b]), [[0, 1], [2, 3]]);
});

test("a playlist pass repeats its groups", () => {
  assert.deepEqual(playOrder(4, [{ a: 1, b: 2, times: 3 }]), [0, 1, 2, 1, 2, 1, 2, 3]);
  assert.deepEqual(spansFromFlags([{ flags: 0 }, { flags: 1 }, { flags: 2 | (3 << 8) }]), [{ a: 1, b: 2, times: 3 }]);
});

test("removing a frame shrinks its group, and drops an emptied one", () => {
  const p = playlist("abc", [group("a", "b")]);
  removeFrame(p, 0);
  assert.deepEqual(p.groups, [group("b", "b")]);
  removeFrame(p, 0);
  assert.deepEqual(p.groups, []);
  assert.equal(ids(p), "c");
});

test("moving a frame out of order drops the group it breaks", () => {
  const p = playlist("abc", [group("a", "b")]);
  moveFrame(p, 0, 2);
  assert.equal(ids(p), "bca");
  assert.deepEqual(p.groups, []);
});

test("repeat counts stay in range", () => {
  assert.deepEqual([0, 1, 7.4, 999, NaN].map(clampTimes), [2, 2, 7, 255, 2]);
});

test("a new text layer is as wide as the display", () => {
  assert.equal(newLayer("text", { id: "t", width: 64 }).w, 64);
  assert.throws(() => newLayer("video", { id: "v" }), /unknown layer type/);
});

test("only a picture bigger than the display is fitted to it", () => {
  const fitted = (w, h) => { const l = newLayer("image", { id: "i" }); fitToDisplay(l, { w, h }, 128, 64); return [l.fit, l.resize]; };
  assert.deepEqual(fitted(32, 32), ["scale", "crisp"]);
  assert.deepEqual(fitted(400, 100), ["width", "smooth"]);
  assert.deepEqual(fitted(100, 400), ["height", "smooth"]);
});
