"""From editor frames to the pictures the display shows (hass-free).

A frame where nothing changes is one picture. With a moving layer or an animated image it becomes a run of
pictures that add up to its display time. When that run repeats itself, one loop is sent with a repeat group.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PIL import Image

from . import encoding, motion, renderer
from .animation import FLASH_PLAYLIST_BYTES, FLASH_RECORD_BYTES


@dataclass
class Assets:
    """What rendering needs besides the frame itself."""

    size: tuple[int, int]
    fonts: object
    images: object = None
    mdi: object = None


@dataclass
class Clip:
    """One editor frame as pictures: the first ``body`` play ``times`` times in a row, the rest once."""

    shots: list[tuple[bytes, int]]  # (RGB565 picture, ms)
    body: int = 0
    times: int = 1
    loop_ms: int | None = None  # time after which what moves is back where it started (or has arrived)
    warnings: dict[str, str] = field(default_factory=dict)  # layer id -> problem
    used: dict[str, str] = field(default_factory=dict)  # layer id -> file or icon drawn


class _Actor:
    """A layer that changes over time."""

    def __init__(self, sprites: list, home: tuple[int, int], playback=None, path=None) -> None:
        self.sprites, self.home, self.playback, self.path = sprites, home, playback, path
        self.clocks = [c for c in (playback, path) if c]

    def draw(self, t: int, size: tuple[int, int]) -> Image.Image:
        canvas = Image.new("RGBA", size, (0, 0, 0, 0))
        sprite = self.sprites[self.playback.state(t) if self.playback else 0]
        canvas.paste(sprite, self.path.state(t) if self.path else self.home)
        return canvas


def _played_image(layer: dict, texts: dict, assets: Assets, max_fps: int, warnings: dict, used: dict):
    """The actor of an image layer whose file is animated, or None if it is not (or must stay still)."""
    if layer["type"] != "image" or layer.get("still") or assets.images is None:
        return None
    found = renderer.find_image(layer, texts.get(layer["id"], layer["path"]), assets.images, warnings, used)
    if found is None:
        return None
    try:
        frames = assets.images.load_animation(found[0])
    except ValueError as err:
        warnings[layer["id"]] = str(err)
        return None
    if frames is None:
        return None
    sprites = [renderer.fit_image(layer, picture) for picture, _ in frames]
    home = (layer["x"], layer["y"])
    path = motion.path_for(layer, home, sprites[0].size, assets.size, max_fps) if "motion" in layer else None
    return _Actor(sprites, home, motion.Playback([ms for _, ms in frames]), path)


def _actor(layer: dict, texts: dict, assets: Assets, max_fps: int, warnings: dict, used: dict):
    """The actor of a visible layer that changes over time, else None."""
    played = _played_image(layer, texts, assets, max_fps, warnings, used)
    if played or "motion" not in layer:
        return played
    drawn = renderer.layer_sprite(
        layer, texts, assets.fonts, assets.size, assets.images, assets.mdi, warnings, used
    )
    if drawn is None:
        return None
    sprite, home = drawn
    return _Actor([sprite], home, path=motion.path_for(layer, home, sprite.size, assets.size, max_fps))


def _stage(frame: dict, texts: dict, assets: Assets, max_fps: int, clip: Clip) -> list:
    """The layers bottom to top, each either a ready canvas or an _Actor."""
    stage = []
    for layer in frame["layers"]:
        if not layer["visible"]:
            continue
        actor = _actor(layer, texts, assets, max_fps, clip.warnings, clip.used)
        if actor:
            stage.append(actor)
            continue
        if "motion" in layer:
            continue  # nothing to move
        drawn = renderer.draw_layer(
            layer, texts, assets.fonts, assets.size, assets.images, assets.mdi, clip.warnings, clip.used
        )
        if drawn:
            stage.append(drawn[0])
    return stage


def _picture(frame: dict, stage: list, t: int, size: tuple[int, int]) -> bytes:
    img = Image.new("RGBA", size, renderer.hex_to_rgb(frame["background"]) + (255,))
    for item in stage:
        img.alpha_composite(item.draw(t, size) if isinstance(item, _Actor) else item)
    return renderer.to_raw565(img)


def _shots(frame: dict, stage: list, clocks: list, duration: int, gap: int, size: tuple[int, int]) -> list:
    """(picture, ms) covering ``duration``; identical neighbours are one."""
    times = motion.change_times(clocks, duration, gap, encoding.MAX_FRAMES)
    shots: list[tuple[bytes, int]] = []
    for start, end in zip(times, [*times[1:], duration]):
        raw = _picture(frame, stage, start, size)
        if shots and shots[-1][0] == raw:
            shots[-1] = raw, shots[-1][1] + end - start
        else:
            shots.append((raw, end - start))
    return shots


def expand_frame(frame: dict, texts: dict[str, str], assets: Assets, can_repeat: bool = True) -> Clip:
    """The pictures of one normalised frame. ``can_repeat``: it is not in a repeat group already (no nesting).

    Raises ValueError when it takes more pictures than the display can hold.
    """
    max_fps = frame.get("max_fps", motion.MAX_FPS)
    gap = max(encoding.MIN_DURATION_MS, 1000 // max_fps)
    clip = Clip([])
    stage = _stage(frame, texts, assets, max_fps, clip)
    clocks = [c for item in stage if isinstance(item, _Actor) for c in item.clocks]
    duration = frame["duration_ms"]
    loop = motion.common_loop_ms(clocks)
    arrivals = [c.length_ms for c in clocks if not c.loops]
    clip.loop_ms = loop or (round(max(arrivals)) if arrivals else None)

    if can_repeat and loop and loop >= 2 * gap and 2 * loop <= duration:
        per_body = -(-duration // (loop * encoding.MAX_REPEAT))  # loops in one repeat, rounded up
        body_ms = loop * per_body
        clip.times = duration // body_ms
        if clip.times >= encoding.MIN_REPEAT:
            body = _shots(frame, stage, clocks, body_ms, gap, assets.size)
            rest = duration - clip.times * body_ms
            tail = _shots(frame, stage, clocks, rest, gap, assets.size) if rest >= encoding.MIN_DURATION_MS else []
            if len(body) > 1:
                clip.shots, clip.body = body + tail, len(body)
                return clip
        clip.times = 1
    clip.shots = _shots(frame, stage, clocks, duration, gap, assets.size)
    return clip


@dataclass
class Show:
    """A whole playlist as the display gets it."""

    shots: list[tuple[bytes, int]] = field(default_factory=list)
    flags: list[int] = field(default_factory=list)
    source: list[int] = field(default_factory=list)  # index of the editor frame behind each picture
    encoded: list[tuple[int, bytes, int]] = field(default_factory=list)  # (encoding, payload, ms)
    problems: list[str] = field(default_factory=list)


def _clip_flags(clip: Clip, word: int) -> list[int]:
    """Flags of a clip's pictures; ``word`` is the flags of the editor frame."""
    flags = [0] * len(clip.shots)
    flags[0] |= word & encoding.FLAG_GROUP_START
    flags[-1] |= word & ~encoding.FLAG_GROUP_START
    if clip.times > 1:
        flags[0] |= encoding.make_flags(True, False)
        flags[clip.body - 1] |= encoding.make_flags(False, True, clip.times)
    return flags


def _grouped(words: list[int]) -> list[bool]:
    """For every editor frame: is it inside a repeat group?"""
    inside, result = False, []
    for word in words:
        inside = inside or bool(word & encoding.FLAG_GROUP_START)
        result.append(inside)
        inside = inside and not word & encoding.FLAG_GROUP_END
    return result


def build(frames: list[dict], texts: list[dict[str, str]], words: list[int], assets: Assets) -> Show:
    """Expand and encode ``frames``. ``words``: their repeat group flags (model.frame_flags).

    Raises ValueError when the display cannot hold the result.
    """
    show = Show()
    for index, (frame, frame_texts, word, grouped) in enumerate(zip(frames, texts, words, _grouped(words), strict=True)):
        label = f"Frame {index + 1} ({frame['name']})"
        try:
            clip = expand_frame(frame, frame_texts, assets, not grouped)
        except ValueError as err:
            raise ValueError(f"{label}: {err}") from err
        for layer_id, message in clip.warnings.items():
            name = next(l["name"] for l in frame["layers"] if l["id"] == layer_id)
            show.problems.append(f"{label}, layer {name!r}: {message}")
        show.shots += clip.shots
        show.flags += _clip_flags(clip, word)
        show.source += [index] * len(clip.shots)
        if len(show.shots) > encoding.MAX_FRAMES:
            raise ValueError(
                f"{label}: the playlist needs more than {encoding.MAX_FRAMES} pictures, more than the display holds"
            )
    show.encoded = [(*encoding.encode_pixels(raw), ms) for raw, ms in show.shots]
    stored = sum(len(payload) + FLASH_RECORD_BYTES for _, payload, _ in show.encoded)
    if stored > FLASH_PLAYLIST_BYTES:
        show.problems.append(
            f"{stored // 1024} KB is too big for the display's flash ({FLASH_PLAYLIST_BYTES // 1024} KB): "
            "it would be lost on reboot"
        )
    return show


def preview(frame: dict, texts: dict[str, str], assets: Assets, can_repeat: bool = True,
            pictures: bool = True) -> dict:
    """One frame's pictures for the editor, with what they cost. ``pictures=False``: the figures only."""
    clip = expand_frame(frame, texts, assets, can_repeat)
    cost = sum(encoding.HEADER_BYTES + len(encoding.encode_pixels(raw)[1]) for raw, _ in clip.shots)
    shots = [
        {"png": renderer.png_data_uri(renderer.device_view(raw, assets.size)), "ms": ms} for raw, ms in clip.shots
    ] if pictures else []
    return {
        "shots": shots,
        "images": len(clip.shots),
        "body": clip.body,
        "times": clip.times,
        "loop_ms": clip.loop_ms,
        "bytes": cost,
        "errors": clip.warnings,
    }
