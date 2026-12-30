"""Turning an animated image (GIF...) into playlist frames."""

import base64
import io

import pytest
from led_playlist_core import animation, model
from PIL import Image

SIZE = (128, 64)
RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)


def gif(colours, durations, size=(32, 32)):
    frames = [Image.new("RGB", size, c) for c in colours]
    buf = io.BytesIO()
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], duration=durations, loop=0)
    return io.BytesIO(buf.getvalue())


def picture(frame):
    png = frame["layers"][0]["png"]
    return Image.open(io.BytesIO(base64.b64decode(png.split(",", 1)[1]))).convert("RGB")


def convert(source, **options):
    return animation.convert(source, SIZE, options)


def test_every_frame_keeps_its_time_and_survives_normalisation():
    result = convert(gif([RED, GREEN, BLUE], [60, 70, 80]))
    assert [f["duration_ms"] for f in result["frames"]] == [60, 70, 80]
    assert [picture(f).getpixel((64, 32)) for f in result["frames"]] == [RED, GREEN, BLUE]
    playlist = model.normalize_playlist({"frames": result["frames"]}, *SIZE)
    assert playlist["frames"] == result["frames"]
    assert result["source"] == {"width": 32, "height": 32, "frames": 3, "duration_ms": 210, "frame_ms": [60, 80]}


def test_contain_shows_the_whole_picture_between_bars_of_the_background_colour():
    shot = picture(convert(gif([RED], [100]), fit="contain", background="#0000ff")["frames"][0])
    assert shot.getpixel((0, 0)) == BLUE and shot.getpixel((31, 32)) == BLUE
    assert shot.getpixel((32, 0)) == RED and shot.getpixel((95, 63)) == RED


@pytest.mark.parametrize("fit", ["crop", "stretch"])
def test_crop_and_stretch_fill_the_panel(fit):
    shot = picture(convert(gif([RED], [100]), fit=fit)["frames"][0])
    assert shot.size == SIZE and shot.getpixel((0, 0)) == RED and shot.getpixel((127, 63)) == RED


def test_crop_focus_chooses_which_part_is_kept():
    src = Image.new("RGB", (128, 128), RED)
    src.paste(BLUE, (0, 64, 128, 128))
    buf = io.BytesIO()
    src.save(buf, "PNG")
    top = picture(convert(io.BytesIO(buf.getvalue()), focus_y=0)["frames"][0])
    bottom = picture(convert(io.BytesIO(buf.getvalue()), focus_y=100)["frames"][0])
    assert top.getpixel((64, 32)) == RED and bottom.getpixel((64, 32)) == BLUE


def test_trim_and_every_nth_keep_the_playing_time():
    source = gif([RED, GREEN, BLUE, RED, GREEN, BLUE], [50, 60, 70, 80, 90, 100])
    result = convert(source, first=2, last=5, every=2)
    assert [f["duration_ms"] for f in result["frames"]] == [130, 170]
    assert [picture(f).getpixel((0, 0)) for f in result["frames"]] == [GREEN, RED]


def test_a_time_per_frame_replaces_the_original_ones():
    result = convert(gif([RED, GREEN, BLUE], [60, 70, 80]), frame_ms=200)
    assert [f["duration_ms"] for f in result["frames"]] == [200, 200, 200]


def test_the_time_per_frame_applies_to_the_frames_that_are_kept():
    result = convert(gif([RED, GREEN, BLUE, RED], [20, 20, 20, 20]), every=2, frame_ms=100)
    assert [f["duration_ms"] for f in result["frames"]] == [100, 100]


def test_no_time_per_frame_keeps_the_original_ones():
    for value in (0, "", None):
        assert [f["duration_ms"] for f in convert(gif([RED, GREEN], [60, 70]), frame_ms=value)["frames"]] == [60, 70]


def test_frames_too_short_for_the_panel_are_merged_so_the_speed_is_kept():
    result = convert(gif([RED, GREEN, BLUE, RED], [20, 20, 20, 20]))
    assert [f["duration_ms"] for f in result["frames"]] == [40, 40]


def test_identical_frames_in_a_row_become_one():
    # Pillow itself merges exact repeats when writing a GIF, so make them equal only once on the panel.
    result = convert(gif([(200, 0, 0), (201, 0, 0), GREEN], [100, 100, 100]))
    assert [f["duration_ms"] for f in result["frames"]] == [200, 100]


def test_fewer_colours_makes_a_smaller_playlist():
    frames = []
    for shift in (0, 40):
        im = Image.radial_gradient("L").resize((128, 64)).point(lambda v, s=shift: (v + s) % 256)
        frames.append(im.convert("RGB"))
    buf = io.BytesIO()
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], duration=100)
    full = convert(io.BytesIO(buf.getvalue()))
    few = convert(io.BytesIO(buf.getvalue()), colors=4)
    assert few["stats"]["bytes"] < full["stats"]["bytes"]
    used = {c for f in few["frames"] for _, c in picture(f).getcolors(9000)}
    assert len(used) <= 4


def test_a_small_area_of_its_own_colour_survives_fewer_colours():
    """A cartoon: a lot of dark blue shades, and a mouth that is small but clearly red."""
    src = Image.new("RGB", SIZE)
    for x in range(128):
        src.paste((x // 4, 20 + x // 3, 60 + x), (x, 0, x + 1, 64))
    mouth = (110, 40, 45)
    src.paste(mouth, (60, 50, 72, 56))
    buf = io.BytesIO()
    src.save(buf, "PNG")
    r, g, b = picture(convert(buf, colors=16)["frames"][0]).getpixel((66, 53))
    assert abs(r - mouth[0]) + abs(g - mouth[1]) + abs(b - mouth[2]) < 30, (r, g, b)


def test_stats_say_whether_the_display_can_save_it():
    result = convert(gif([RED, GREEN], [100, 100]))
    stats = result["stats"]
    assert stats["frames"] == 2 and stats["duration_ms"] == 200
    assert 0 < stats["bytes"] < 1000 and stats["fits_flash"] is True


def test_too_many_frames_is_refused_with_a_way_out():
    colours = [(i % 2 * 255, i, 0) for i in range(model.MAX_UI_FRAMES + 2)]
    with pytest.raises(ValueError, match="every"):
        convert(gif(colours, [50] * len(colours), size=(8, 8)))


def test_unreadable_file_is_refused():
    with pytest.raises(ValueError, match="readable"):
        convert(io.BytesIO(b"not a picture"))
