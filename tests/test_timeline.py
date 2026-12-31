"""Frames that change while they are shown: moving layers, animated images, and the pictures made of them."""

import pytest
from led_playlist_core import encoding, fonts, images, model, motion, timeline
from PIL import Image

W, H = 128, 64
WHITE = 0xFFFF


@pytest.fixture
def assets(tmp_path):
    Image.new("RGB", (8, 8), "white").save(tmp_path / "box.png")
    red, blue = (Image.new("RGB", (8, 8), c) for c in ("red", "blue"))
    red.save(tmp_path / "blink.gif", save_all=True, append_images=[blue], duration=100, loop=0)
    return timeline.Assets((W, H), fonts.FontRegistry([]), images.ImageStore(tmp_path))


def frame(*layers, duration=1000, **extra):
    raw = {"duration_ms": duration, "background": "#000000", "layers": list(layers), **extra}
    return model.normalize_frame(raw, W, H)


def image(path="box.png", x=0, y=0, **extra):
    return {"id": path.split(".")[0], "type": "image", "path": path, "x": x, "y": y, **extra}


def expand(f, assets, **kwargs):
    return timeline.expand_frame(f, {}, assets, **kwargs)


def lit(raw):
    """Bounding box (x0, y0, x1, y1) of the pixels that are not black, or None."""
    img = Image.frombytes("RGB", (W, H), bytes(b for i in range(0, len(raw), 2) for b in (raw[i] or raw[i + 1],) * 3))
    return img.getbbox()


def colour(raw, x, y):
    i = 2 * (y * W + x)
    return int.from_bytes(raw[i:i + 2], "big")


def test_a_still_frame_is_one_picture(assets):
    clip = expand(frame(image(), duration=3000), assets)
    assert [ms for _, ms in clip.shots] == [3000]
    assert clip.loop_ms is None


def test_slide_moves_to_the_target_and_stays(assets):
    f = frame(image(motion={"mode": "slide", "speed": 10, "to_x": 5, "to_y": 0}), duration=2000)
    clip = expand(f, assets)
    assert [ms for _, ms in clip.shots] == [100, 100, 100, 100, 100, 1500]
    assert [lit(raw)[0] for raw, _ in clip.shots] == [0, 1, 2, 3, 4, 5]
    assert clip.loop_ms == 500


def test_fast_motion_moves_several_pixels_and_keeps_its_speed(assets):
    f = frame(image(motion={"mode": "slide", "speed": 100, "to_x": 100, "to_y": 0}), duration=2000)
    clip = expand(f, assets)
    assert [lit(raw)[0] for raw, _ in clip.shots[:4]] == [0, 4, 8, 12]
    assert {ms for _, ms in clip.shots[:-1]} == {40}
    assert clip.loop_ms == 1000


def test_fewer_images_per_second_means_bigger_steps(assets):
    moving = image(motion={"mode": "slide", "speed": 20, "to_x": 40, "to_y": 0})
    assert len(expand(frame(moving, duration=3000), assets).shots) == 41
    clip = expand(frame(moving, duration=3000, max_fps=5), assets)
    assert [lit(raw)[0] for raw, _ in clip.shots[:3]] == [0, 4, 8]
    assert clip.shots[0][1] == 200


def test_scroll_enters_from_one_side_and_leaves_on_the_other(assets):
    f = frame(image(y=10, motion={"mode": "scroll", "speed": 25, "direction": "left"}), duration=136 * 40)
    clip = expand(f, assets)
    boxes = [lit(raw) for raw, _ in clip.shots]
    assert boxes[0] is None and boxes[1] == (127, 10, 128, 18) and boxes[-1] == (0, 10, 1, 18)
    assert clip.loop_ms == 136 * 40
    assert sum(ms for _, ms in clip.shots) == 136 * 40


def test_bounce_stays_inside_its_box(assets):
    motion_ = {"mode": "bounce", "speed": 25, "direction": "down-right", "box": [10, 20, 20, 12]}
    clip = expand(frame(image(motion=motion_), duration=2000), assets, can_repeat=False)
    boxes = [lit(raw) for raw, _ in clip.shots]
    assert boxes[0] == (10, 20, 18, 28)
    assert min(b[0] for b in boxes) == 10 and max(b[2] for b in boxes) == 30
    assert min(b[1] for b in boxes) == 20 and max(b[3] for b in boxes) == 32


def test_an_animated_image_plays_for_the_frame_time(assets):
    clip = expand(frame(image("blink.gif"), duration=400), assets, can_repeat=False)
    assert [ms for _, ms in clip.shots] == [100] * 4
    assert [colour(raw, 0, 0) for raw, _ in clip.shots] == [0xF800, 0x001F] * 2


def test_still_shows_the_first_frame_only(assets):
    clip = expand(frame(image("blink.gif", still=True), duration=400), assets)
    assert len(clip.shots) == 1


def test_a_loop_is_sent_once_and_repeated(assets):
    clip = expand(frame(image("blink.gif"), duration=1100), assets)
    assert (clip.body, clip.times) == (2, 5)
    assert [ms for _, ms in clip.shots] == [100, 100, 100]  # one loop, then the rest of the time
    flat = expand(frame(image("blink.gif"), duration=1100), assets, can_repeat=False)
    assert len(flat.shots) == 11


def test_playlist_flags_cover_the_pictures_of_the_grouped_frames(assets):
    moving = frame(image("blink.gif"), duration=1000)
    still = frame(image(), duration=1000)
    playlist = {"frames": [{**still, "id": "a"}, {**moving, "id": "b"}, {**still, "id": "c"}],
                "groups": [{"first": "a", "last": "b", "times": 3}]}
    show = timeline.build(playlist["frames"], [{}] * 3, model.frame_flags(playlist), assets)
    assert len(show.shots) == 12  # no group inside a group: the loop is written out
    assert show.source == [0, *[1] * 10, 2]
    assert show.flags[0] == encoding.FLAG_GROUP_START
    assert show.flags[10] == encoding.make_flags(False, True, 3)
    assert not any(show.flags[1:10])
    encoding.check_flags(show.flags)

    alone = timeline.build([moving, still], [{}] * 2, [0, 0], assets)
    assert len(alone.shots) == 3
    assert alone.flags == [encoding.FLAG_GROUP_START, encoding.make_flags(False, True, 5), 0]
    encoding.check_flags(alone.flags)


def test_long_moving_text_is_not_cut_to_the_display(assets):
    text = {"id": "t", "type": "text", "text": "W" * 40, "wrap": False, "size": 12, "y": 4,
            "motion": {"mode": "scroll", "speed": 500}}
    clip = expand(frame(text, duration=10_000), assets)
    assert clip.loop_ms > (W + 300) * 2  # the whole text crosses, not just a display width of it


def test_too_many_pictures_is_an_error(assets):
    f = frame(image(motion={"mode": "bounce", "speed": 25}), duration=3_600_000)
    with pytest.raises(ValueError, match="pictures"):
        expand(f, assets, can_repeat=False)


def test_motion_is_cleaned(assets):
    assert motion.normalize_motion({"mode": "spin"}, W, H) is None
    cleaned = motion.normalize_motion({"mode": "bounce", "speed": "9999", "box": [1]}, W, H)
    assert cleaned == {"mode": "bounce", "speed": 500, "direction": "down-right", "box": [0, 0, W, H]}
    plain = frame(image())
    assert "motion" not in plain["layers"][0] and "max_fps" not in plain
