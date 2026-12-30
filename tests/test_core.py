import base64
import io
import random
import struct

import pytest
from led_playlist_core import encoding, fonts, model, renderer
from PIL import Image

W, H = 128, 64
SIZE = (W, H)


# ---------------------------------------------------------------- encoding
def test_header_is_20_bytes_big_endian():
    msg = encoding.build_message(
        encoding=1, payload=b"\x00\xAA\xBB", version=0x01020304, index=5, count=9,
        duration_ms=1234, width=W, height=H,
    )
    assert msg[:20] == struct.pack(">BBHIHHIHH", 1, 1, 0, 0x01020304, 5, 9, 1234, 128, 64)
    assert msg[20:] == b"\x00\xAA\xBB"


def test_rgb565_known_values():
    assert encoding.rgb_to_rgb565_be(bytes([255, 0, 0])) == b"\xF8\x00"
    assert encoding.rgb_to_rgb565_be(bytes([0, 255, 0])) == b"\x07\xE0"
    assert encoding.rgb_to_rgb565_be(bytes([0, 0, 255])) == b"\x00\x1F"
    assert encoding.rgb_to_rgb565_be(bytes([255, 255, 255])) == b"\xFF\xFF"


def test_rgb565_expand_matches_firmware_replication():
    # firmware: (r5<<3)|(r5>>2), (g6<<2)|(g6>>4), (b5<<3)|(b5>>2)
    assert encoding.rgb565_be_to_rgb(b"\xFF\xFF") == bytes([255, 255, 255])
    assert encoding.rgb565_be_to_rgb(b"\x00\x00") == bytes([0, 0, 0])
    assert encoding.rgb565_be_to_rgb(b"\xF8\x00") == bytes([255, 0, 0])


def test_rgb565_roundtrip_is_stable():
    rnd = random.Random(1)
    rgb = bytes(rnd.randrange(256) for _ in range(3 * 500))
    once = encoding.rgb565_be_to_rgb(encoding.rgb_to_rgb565_be(rgb))
    twice = encoding.rgb565_be_to_rgb(encoding.rgb_to_rgb565_be(once))
    assert once == twice


@pytest.mark.parametrize("seed", range(20))
def test_rle_roundtrip_random(seed):
    rnd = random.Random(seed)
    px = []
    while len(px) < W * H:
        run = rnd.choice([1, 1, 2, 3, 5, 129, 130, 300])
        v = bytes([rnd.randrange(4) * 60, rnd.randrange(4) * 60])
        px += [v] * run
    raw = b"".join(px[: W * H])
    assert encoding.rle_decode(encoding.rle_encode(raw), W * H) == raw


def test_rle_blank_and_worst_case():
    blank = b"\x00\x00" * (W * H)
    rle = encoding.rle_encode(blank)
    assert len(rle) < 200
    enc, payload = encoding.encode_pixels(blank)
    assert enc == encoding.ENC_RLE and payload == rle

    rnd = random.Random(7)
    noise = bytes(rnd.randrange(256) for _ in range(W * H * 2))
    enc, payload = encoding.encode_pixels(noise)
    assert enc == encoding.ENC_RAW and payload == noise  # RLE would be larger, raw wins


def test_rle_run_boundaries():
    # a run of exactly 129 and 130 pixels must split correctly
    for n in (2, 3, 128, 129, 130, 258):
        raw = b"\x12\x34" * n + b"\x00\x01"
        assert encoding.rle_decode(encoding.rle_encode(raw), n + 1) == raw


def test_rle_decode_rejects_malformed():
    with pytest.raises(ValueError):
        encoding.rle_decode(b"\x80", 2)  # repeat without pixel
    with pytest.raises(ValueError):
        encoding.rle_decode(b"\x00\x00\x00", 2)  # covers 1 pixel, expected 2
    with pytest.raises(ValueError):
        encoding.rle_decode(b"\xFF\x00\x00", 2)  # run longer than the frame


def test_message_roundtrip_through_firmware_parser():
    img = Image.new("RGB", SIZE, (10, 200, 30))
    raw = renderer.to_raw565(img)
    enc, payload = encoding.encode_pixels(raw)
    msg = encoding.build_message(
        encoding=enc, payload=payload, version=42, index=0, count=1,
        duration_ms=500, width=W, height=H,
    )
    parsed = encoding.parse_message(msg)
    assert parsed["raw565"] == raw and parsed["version"] == 42 and parsed["duration_ms"] == 500


def test_version_never_zero_and_content_derived():
    raw = b"\x00\x00" * (W * H)
    v1 = encoding.compute_version([(raw, 1000)], W, H)
    assert v1 == encoding.compute_version([(raw, 1000)], W, H) != 0
    assert v1 != encoding.compute_version([(raw, 1001)], W, H)
    assert v1 != encoding.compute_version([(raw, 1000)], W, H, salt=5)


# ---------------------------------------------------------------- repeat groups
def _sheet_flags():
    """Frames 1-4 x3, frame 5 once, frames 6-7 x5 (the example from the feature request)."""
    mk = encoding.make_flags
    return [mk(True, False), 0, 0, mk(False, True, 3), 0, mk(True, False), mk(False, True, 5)]


def test_group_flags_in_header_and_parser():
    flags = encoding.make_flags(False, True, 3)
    assert flags == 0x0302
    msg = encoding.build_message(
        encoding=0, payload=b"\x00\x00" * (W * H), version=7, index=0, count=1,
        duration_ms=100, width=W, height=H, flags=flags,
    )
    assert struct.unpack_from(">H", msg, 2)[0] == 0x0302
    parsed = encoding.parse_message(msg)
    assert (parsed["group_start"], parsed["group_end"], parsed["repeat"]) == (False, True, 3)
    assert encoding.make_flags(True, False, 9) == 0x0001  # the count only counts on the end frame
    assert encoding.make_flags(True, True, 4) == 0x0403  # one-frame group


def test_play_order_follows_the_repeat_signs():
    assert encoding.play_order(_sheet_flags()) == [0, 1, 2, 3] * 3 + [4] + [5, 6] * 5
    assert encoding.play_order([0, 0, 0]) == [0, 1, 2]
    assert encoding.play_order([encoding.make_flags(True, True, 4)]) == [0] * 4


@pytest.mark.parametrize(
    "flags",
    [
        [encoding.make_flags(True, False)],  # never closed
        [encoding.make_flags(False, True, 3)],  # ends without a start
        [encoding.make_flags(True, False), encoding.make_flags(True, False), encoding.make_flags(False, True, 2)],  # nested
        [encoding.make_flags(True, True, 1)],  # repeat below 2
        [0x0001, 0x0302 | 0x0000, 0x0301],  # count on a frame that ends nothing
        [0x0100],
    ],
)
def test_invalid_groups_are_rejected(flags):
    with pytest.raises(ValueError):
        encoding.check_flags(flags)


def test_version_depends_on_groups_but_not_on_empty_flags():
    raw = b"\x00\x00" * (W * H)
    frames = [(raw, 1000), (raw, 1000)]
    plain = encoding.compute_version(frames, W, H)
    assert encoding.compute_version(frames, W, H, flags=[0, 0]) == plain  # playlists without groups keep their id
    g3 = [encoding.make_flags(True, False), encoding.make_flags(False, True, 3)]
    g4 = [encoding.make_flags(True, False), encoding.make_flags(False, True, 4)]
    assert len({plain, encoding.compute_version(frames, W, H, flags=g3), encoding.compute_version(frames, W, H, flags=g4)}) == 3


def _frames(n):
    return [{"id": f"f{i}"} for i in range(n)]


def test_normalize_groups_keeps_only_valid_ones():
    frames = _frames(7)
    g = model.normalize_groups(
        [
            {"first": "f5", "last": "f6", "times": 5},
            {"first": "f0", "last": "f3", "times": 3},
            {"first": "f2", "last": "f4", "times": 9},  # overlaps the group starting earlier: dropped
            {"first": "f4", "last": "f4", "times": 1},  # one play is not a group
            {"first": "f3", "last": "f1", "times": 2},  # backwards
            {"first": "nope", "last": "f1", "times": 2},  # unknown frame
            {"first": "f4", "last": "f4", "times": 999},  # clamped to 255
            "junk",
        ],
        frames,
    )
    assert g == [
        {"first": "f0", "last": "f3", "times": 3},
        {"first": "f4", "last": "f4", "times": 255},
        {"first": "f5", "last": "f6", "times": 5},
    ]
    assert model.normalize_groups(None, frames) == []


def test_playlist_groups_survive_normalisation_and_become_flags():
    def fr(i):
        return {"id": f"f{i}", "layers": []}

    raw = {
        "frames": [fr(i) for i in range(7)],
        "groups": [{"first": "f0", "last": "f3", "times": 3}, {"first": "f5", "last": "f6", "times": 5}],
    }
    pl = model.normalize_playlist(raw, W, H)
    assert pl["groups"] == raw["groups"]
    assert model.frame_flags(pl) == _sheet_flags()
    encoding.check_flags(model.frame_flags(pl))
    # deleting a group's last frame in the editor must not leave a dangling group
    raw["frames"].pop(6)
    assert model.normalize_playlist(raw, W, H)["groups"] == [{"first": "f0", "last": "f3", "times": 3}]


def test_playlist_without_groups_has_no_flags():
    pl = model.default_playlist(W, H)
    assert pl["groups"] == [] and model.frame_flags(pl) == [0]


# ---------------------------------------------------------------- model
def _png_data_uri(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return model.PNG_PREFIX + base64.b64encode(buf.getvalue()).decode()


def test_normalize_clamps_and_drops_garbage():
    pl = model.normalize_playlist(
        {
            "frames": [
                {
                    "id": "bad id with spaces",
                    "duration_ms": 1,
                    "background": "red",
                    "layers": [
                        {"type": "text", "text": "x", "size": 9999, "color": "nope", "align": "??"},
                        {"type": "evil"},
                        "junk",
                        {"type": "pixels", "png": "data:image/png;base64,@@@"},
                    ],
                }
            ]
        },
        W,
        H,
    )
    f = pl["frames"][0]
    assert f["duration_ms"] == model.MIN_DURATION_MS
    assert f["background"] == "#000000"
    assert len(f["layers"]) == 2
    t = f["layers"][0]
    assert t["size"] == 256 and t["color"] == "#ffffff" and t["align"] == "left"
    assert f["layers"][1]["png"].startswith(model.PNG_PREFIX)  # invalid png replaced by blank
    assert " " not in f["id"]


def test_normalize_empty_gives_default():
    assert len(model.normalize_playlist({}, W, H)["frames"]) == 1


def test_normalize_limits():
    pl = model.normalize_playlist({"frames": [{} for _ in range(1000)]}, W, H)
    assert len(pl["frames"]) == model.MAX_UI_FRAMES
    assert len({f["id"] for f in pl["frames"]}) == len(pl["frames"])


# ---------------------------------------------------------------- renderer
@pytest.fixture(scope="module")
def reg(tmp_path_factory):
    return fonts.FontRegistry([("fonts", tmp_path_factory.mktemp("fonts"))])


def test_background_only(reg):
    frame = model.normalize_frame({"background": "#102030", "layers": []}, W, H)
    img, _ = renderer.render_frame(frame, {}, reg, SIZE)
    assert img.size == SIZE and set(img.get_flattened_data()) == {(0x10, 0x20, 0x30)}


def test_pixel_layer_painting_and_transparency(reg):
    layer_img = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    layer_img.putpixel((3, 4), (255, 0, 0, 255))
    layer_img.putpixel((127, 63), (0, 255, 0, 255))
    frame = model.normalize_frame(
        {"background": "#000040", "layers": [{"type": "pixels", "png": _png_data_uri(layer_img)}]}, W, H
    )
    img, _ = renderer.render_frame(frame, {}, reg, SIZE)
    assert img.getpixel((3, 4)) == (255, 0, 0)
    assert img.getpixel((127, 63)) == (0, 255, 0)
    assert img.getpixel((0, 0)) == (0, 0, 0x40)  # transparent -> background shows through


def test_smaller_png_is_pasted_not_scaled(reg):
    small = Image.new("RGBA", (10, 10), (255, 255, 255, 255))
    frame = model.normalize_frame(
        {"layers": [{"type": "pixels", "png": _png_data_uri(small)}]}, W, H
    )
    img, _ = renderer.render_frame(frame, {}, reg, SIZE)
    assert img.getpixel((9, 9)) == (255, 255, 255) and img.getpixel((10, 10)) == (0, 0, 0)


def _text_frame(**kw):
    layer = {"type": "text", "text": "Hi", "color": "#ff0000", "size": 16, **kw}
    return model.normalize_frame({"layers": [layer]}, W, H)


def test_text_crisp_has_no_antialias_colors(reg):
    img, boxes = renderer.render_frame(_text_frame(antialias=False), {}, reg, SIZE)
    colors = set(img.get_flattened_data())
    assert colors == {(0, 0, 0), (255, 0, 0)}  # strictly two colors: no blending
    assert len(boxes) == 1


class _OvershootFont:
    """Proxy for a real font whose glyph boxes poke exactly `over` px above the ascender and below the descender.

    Mimics pixel fonts (e.g. Press Start 2P) rendered at sizes off their native grid.
    """

    def __init__(self, font, over):
        self._font, self._over = font, over

    def __getattr__(self, name):
        return getattr(self._font, name)

    def getbbox(self, text, *args, **kw):
        left, _, right, _ = self._font.getbbox(text, *args, **kw)
        ascent, descent = self._font.getmetrics()
        return left, -self._over, right, ascent + descent + self._over


class _OvershootFonts:
    def __init__(self, base, over):
        self._base, self._over = base, over

    def load(self, font_id, size):
        return _OvershootFont(self._base.load(font_id, size), self._over)


def test_text_box_contains_glyph_overshoot(reg):
    frame = _text_frame(text="8.6C", size=12, y=20, antialias=False)
    layer = frame["layers"][0]
    _, plain = renderer.render_text_layer(layer, "8.6C", reg, SIZE)
    canvas, box = renderer.render_text_layer(layer, "8.6C", _OvershootFonts(reg, 2), SIZE)
    assert box[3] == plain[3] + 4  # 2 px of padding above and below
    top = min(y for y in range(H) for x in range(W) if canvas.getpixel((x, y))[3])
    assert top == layer["y"] + 2  # drawing was pushed down by the overshoot, so ink stays in the box


def test_text_without_overshoot_is_unchanged(reg):
    frame = _text_frame(text="Hi", size=16, y=10)
    layer = frame["layers"][0]
    _, box = renderer.render_text_layer(layer, "Hi", reg, SIZE)
    font = reg.load(layer["font"], layer["size"])
    ascent, descent = font.getmetrics()
    top, bottom = font.getbbox("Hi", anchor="la")[1::2]
    if top >= 0 and bottom <= ascent + descent:
        assert box[3] == ascent + descent


def test_text_antialias_blends(reg):
    img, _ = renderer.render_frame(_text_frame(antialias=True, size=20), {}, reg, SIZE)
    assert len(set(img.get_flattened_data())) > 2


def test_text_uses_resolved_template_output(reg):
    frame = _text_frame(text="{{ states('x') }}")
    lid = frame["layers"][0]["id"]
    a, _ = renderer.render_frame(frame, {lid: "AAAA"}, reg, SIZE)
    b, _ = renderer.render_frame(frame, {lid: ""}, reg, SIZE)
    assert a.tobytes() != b.tobytes() and set(b.get_flattened_data()) == {(0, 0, 0)}


def test_text_alignment_moves_ink(reg):
    def ink_bbox(align):
        img, _ = renderer.render_frame(_text_frame(align=align, wrap=False), {}, reg, SIZE)
        return img.convert("L").point(lambda v: 255 if v else 0).getbbox()

    left, center, right = ink_bbox("left"), ink_bbox("center"), ink_bbox("right")
    assert left[0] < center[0] < right[0]
    assert right[2] <= W


def test_text_wrap_and_newlines(reg):
    frame = _text_frame(text="aaa bbb ccc ddd eee fff", w=40, size=10)
    img, boxes = renderer.render_frame(frame, {}, reg, SIZE)
    lid = frame["layers"][0]["id"]
    assert boxes[lid][3] > 2 * 10  # several wrapped lines
    ink_right = img.convert("L").point(lambda v: 255 if v else 0).getbbox()[2]
    assert ink_right <= 41  # stays inside the 40 px box
    _, boxes1 = renderer.render_frame(_text_frame(text="a\nb\nc", size=10), {}, reg, SIZE)
    assert list(boxes1.values())[0][3] >= 30


def test_colour_tags_parse():
    parse = renderer.parse_colour_tags
    assert parse("plain", "#112233") == ("plain", ["#112233"] * 5)
    assert parse("a[c=#F00]b[/c]c", "#000000") == ("abc", ["#000000", "#ff0000", "#000000"])
    # nesting: the inner tag wins, then the outer colour comes back
    assert parse("[c=#00f]x[c=#0f0]y[/c]z[/c]w", "#fff000")[1] == ["#0000ff", "#00ff00", "#0000ff", "#fff000"]
    # an unclosed tag runs to the end, a stray closing tag is ignored
    assert parse("[c=#00f]ab", "#000000") == ("ab", ["#0000ff"] * 2)
    assert parse("a[/c]b", "#000000") == ("ab", ["#000000"] * 2)
    # escaped and invalid tags stay visible as text
    assert parse("[[c=#f00]x[[/c]", "#000000")[0] == "[c=#f00]x[/c]"
    assert parse("[c=red]x[c=#ggg]y[c=]", "#000000")[0] == "[c=red]x[c=#ggg]y[c=]"
    assert parse("[1] [2]", "#000000")[0] == "[1] [2]"


def _colours(img):
    return set(img.get_flattened_data()) - {(0, 0, 0)}


def test_colour_tags_draw_each_run_in_its_colour(reg):
    frame = _text_frame(text="[c=#00ff00]ab[/c] cd [c=#0000ff]ef[/c]", color="#ff0000", antialias=False)
    img, boxes = renderer.render_frame(frame, {}, reg, SIZE)
    assert _colours(img) == {(0, 255, 0), (255, 0, 0), (0, 0, 255)}
    # runs follow each other left to right: green, then red, then blue
    def xs(rgb):
        return [i % W for i, px in enumerate(img.get_flattened_data()) if px == rgb]
    assert max(xs((0, 255, 0))) < min(xs((255, 0, 0))) and max(xs((255, 0, 0))) < min(xs((0, 0, 255)))


def test_colour_tags_do_not_change_the_layout(reg):
    for kw in ({}, {"align": "center", "w": 100}, {"align": "right", "w": 100}, {"antialias": True}, {"size": 8}):
        kw = {"antialias": False, **kw}
        plain, box_plain = renderer.render_frame(_text_frame(text="Hello world", **kw), {}, reg, SIZE)
        tagged, box_tag = renderer.render_frame(
            _text_frame(text="He[c=#00ff00]llo[/c] w[c=#0000ff]or[/c]ld", **kw), {}, reg, SIZE)
        assert list(box_tag.values()) == list(box_plain.values())
        def ink(im):
            return {i for i, px in enumerate(im.get_flattened_data()) if px != (0, 0, 0)}
        assert ink(tagged) == ink(plain)


def test_colour_tag_carries_over_wrapped_lines(reg):
    frame = _text_frame(text="[c=#00ff00]aaa bbb ccc ddd eee[/c]", w=40, size=10, antialias=False)
    img, boxes = renderer.render_frame(frame, {}, reg, SIZE)
    assert boxes[frame["layers"][0]["id"]][3] > 2 * 10  # it did wrap
    assert _colours(img) == {(0, 255, 0)}  # every line is green, none falls back to the layer colour


def test_colour_tags_with_antialiasing_and_valign(reg):
    frame = _text_frame(text="[c=#00ff00]Hi[/c]\nthere", antialias=True, valign="middle", h=40)
    img, _ = renderer.render_frame(frame, {}, reg, SIZE)
    assert any(g > r and g > b for r, g, b in _colours(img))  # green ink exists
    assert any(r > g and r > b for r, g, b in _colours(img))  # and the layer colour on line two


def test_hidden_layer_not_rendered(reg):
    frame = _text_frame()
    frame["layers"][0]["visible"] = False
    img, boxes = renderer.render_frame(frame, {}, reg, SIZE)
    assert set(img.get_flattened_data()) == {(0, 0, 0)} and not boxes


def test_layer_order_top_wins(reg):
    red = Image.new("RGBA", SIZE, (255, 0, 0, 255))
    blue = Image.new("RGBA", SIZE, (0, 0, 255, 255))
    frame = model.normalize_frame(
        {"layers": [{"type": "pixels", "png": _png_data_uri(red)}, {"type": "pixels", "png": _png_data_uri(blue)}]},
        W,
        H,
    )
    img, _ = renderer.render_frame(frame, {}, reg, SIZE)
    assert img.getpixel((0, 0)) == (0, 0, 255)


def test_device_view_quantises_to_565(reg):
    frame = model.normalize_frame({"background": "#010203", "layers": []}, W, H)
    img, _ = renderer.render_frame(frame, {}, reg, SIZE)
    shown = renderer.device_view(renderer.to_raw565(img), SIZE)
    assert shown.getpixel((0, 0)) == (0, 0, 0)  # 1/2/3 are below 565 precision


# ---------------------------------------------------------------- fonts
def test_font_registry_scans_and_loads(tmp_path):
    import shutil

    from PIL import ImageFont

    # borrow any TrueType font Pillow can find to prove scan + id + load work
    f = ImageFont.load_default(12)
    assert f is not None
    candidates = [
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    import os

    src = next((c for c in candidates if os.path.exists(c) and c.endswith(".ttf")), None)
    if src is None:
        pytest.skip("no system .ttf available")
    (tmp_path / "sub").mkdir()
    shutil.copy(src, tmp_path / "sub" / "My Font.ttf")
    reg = fonts.FontRegistry([("fonts", tmp_path)])
    items = reg.list()
    assert [i["id"] for i in items] == ["fonts:sub/My Font.ttf"]
    assert "path" not in items[0]
    assert reg.load("fonts:sub/My Font.ttf", 14).size == 14
    assert reg.load("fonts:../../etc/passwd", 14) is not None  # unknown id never touches the FS


def test_google_css_parsing():
    css = """@font-face { font-family: 'X'; src: url(https://fonts.gstatic.com/s/x/v1/a.ttf) format('truetype'); }"""
    assert fonts.parse_google_css(css).endswith("a.ttf")
    with pytest.raises(ValueError):
        fonts.parse_google_css("src: url(https://evil.example/a.ttf) format('truetype');")
    assert fonts.google_font_filename("Press Start 2P", 400, False) == "PressStart2P-400.ttf"


# ---------------------------------------------------------------- fallback
def test_bad_value_detection():
    for bad in ("unavailable", "Unknown", "sensor is unavailable", "UNKNOWN"):
        assert model.is_bad_value(bad)
    for ok in ("21.4C", "", "unknowning", "known", "--"):
        assert not model.is_bad_value(ok)


def test_text_layer_fallback_normalised():
    layer = model.normalize_layer({"type": "text", "text": "x"}, W, H)
    assert layer["fallback"] == "--"
    layer = model.normalize_layer({"type": "text", "text": "x", "fallback": "n/a"}, W, H)
    assert layer["fallback"] == "n/a"
    assert model.normalize_layer({"type": "text", "fallback": 5}, W, H)["fallback"] == "--"


# ---------------------------------------------------------------- image layers
from led_playlist_core import images as imglib  # noqa: E402

from tests.conftest import PKG_DIR  # noqa: E402


def _store(tmp_path):
    root = tmp_path / "images"
    root.mkdir()
    return imglib.ImageStore(root)


def _png_bytes(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_image_resolve_rejects_escapes(tmp_path):
    st = _store(tmp_path)
    (tmp_path / "secret.png").write_bytes(_png_bytes(Image.new("RGBA", (2, 2), (1, 2, 3, 255))))
    (st.root / "ok.png").write_bytes(_png_bytes(Image.new("RGBA", (2, 2), (1, 2, 3, 255))))
    (st.root / "evil.png").symlink_to(tmp_path / "secret.png")
    (st.root / "notes.txt").write_text("x")
    assert st.resolve("ok.png") is not None
    for bad in ["../secret.png", "/etc/passwd", "a/../../secret.png", "..\\secret.png", "evil.png",
                "notes.txt", "", "   ", None, 5, "ok.png/..", "nope.png", ".hidden.png", "a//b.png"]:
        assert st.resolve(bad) is None, bad
        assert st.load(bad) is None, bad


def test_image_load_limits_and_corrupt(tmp_path):
    st = _store(tmp_path)
    (st.root / "wide.png").write_bytes(_png_bytes(Image.new("RGBA", (3000, 4))))
    (st.root / "broken.png").write_bytes(b"not a png")
    wide = st.load("wide.png")  # bigger than it needs to be: shrunk, not refused
    assert wide.width == imglib.MAX_WORK_SIDE and 1 <= wide.height <= 2
    assert st.load("broken.png") is None


def test_recolor_nearest_tolerance_and_crisp_alpha():
    im = Image.new("RGBA", (4, 1))
    im.putpixel((0, 0), (255, 200, 0, 255))      # exact sun
    im.putpixel((1, 0), (250, 190, 10, 255))     # near sun: snaps
    im.putpixel((2, 0), (0, 0, 255, 255))        # unrelated: untouched
    im.putpixel((3, 0), (255, 200, 0, 100))      # half transparent: dropped when crisp
    out = imglib.recolor(im, {"#ffc800": "#00ff00"}, 40, True)
    assert out.getpixel((0, 0)) == (0, 255, 0, 255)
    assert out.getpixel((1, 0)) == (0, 255, 0, 255)
    assert out.getpixel((2, 0)) == (0, 0, 255, 255)
    assert out.getpixel((3, 0))[3] == 0
    soft = imglib.recolor(im, {"#ffc800": "#00ff00"}, 40, False)
    assert soft.getpixel((3, 0)) == (0, 255, 0, 100)
    tight = imglib.recolor(im, {"#ffc800": "#00ff00"}, 2, True)
    assert tight.getpixel((1, 0)) == (250, 190, 10, 255)


def test_recolor_picks_nearest_source_for_each_part():
    im = Image.new("RGBA", (2, 1))
    im.putpixel((0, 0), (180, 190, 200, 255))
    im.putpixel((1, 0), (40, 120, 255, 255))
    out = imglib.recolor(im, {"#b4bec8": "#ff0000", "#2878ff": "#0000ff"}, 60)
    assert out.getpixel((0, 0))[:3] == (255, 0, 0) and out.getpixel((1, 0))[:3] == (0, 0, 255)


def test_scale_and_palette(tmp_path):
    st = _store(tmp_path)
    im = Image.new("RGBA", (2, 2), (10, 20, 30, 255))
    im.putpixel((0, 0), (200, 0, 0, 255))
    im.putpixel((1, 1), (0, 0, 0, 0))
    (st.root / "a.png").write_bytes(_png_bytes(im))
    assert imglib.scale_nearest(im, 3).size == (6, 6)
    assert imglib.scale_nearest(im, 1) is im
    assert st.palette("a.png") == ["#0a141e", "#c80000"] or set(st.palette("a.png")) == {"#0a141e", "#c80000"}
    assert st.palette("missing.png") == []


def test_save_upload_validation(tmp_path):
    st = _store(tmp_path)
    good = _png_bytes(Image.new("RGBA", (16, 16), (255, 0, 0, 255)))
    assert st.save_upload("mine/sun.png", good) == "mine/sun.png"
    assert st.load("mine/sun.png") is not None
    for name, data in [("../x.png", good), ("a.txt", good), ("x.png", b"garbage"),
                       ("x.png", good + b"\0" * imglib.MAX_UPLOAD_BYTES), ("", good), ("a/../b.png", good)]:
        with pytest.raises(ValueError):
            st.save_upload(name, data)
    assert not (tmp_path / "x.png").exists()


def _photo_jpeg(size=(2016, 1512), orientation=6):
    """A phone-like JPEG: noisy, with a red block at the stored top-left and an EXIF rotation flag."""
    from PIL import ImageDraw

    im = Image.merge("RGB", [Image.effect_noise(size, 60) for _ in range(3)])  # thousands of colours, like a photo
    ImageDraw.Draw(im).rectangle((0, 0, size[0] // 5, size[1] // 5), fill=(255, 0, 0))
    exif = Image.Exif()
    exif[0x0112] = orientation
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90, exif=exif)
    return buf.getvalue()


def test_big_photo_upload_is_kept_and_drawn_shrunk_and_upright(tmp_path):
    st = _store(tmp_path)
    data = _photo_jpeg()
    assert len(data) > 1_000_000  # over the old 1 MB limit, and 2016 px is over the old 512 px limit
    assert st.save_upload("phone/IMG_1.jpg", data) == "phone/IMG_1.jpg"
    assert (tmp_path / "images" / "phone" / "IMG_1.jpg").read_bytes() == data  # the original is stored as sent
    # listed the way people see it: stored sideways (EXIF 6), so 1512 wide and 2016 high
    assert st.list() == [{"id": "phone/IMG_1.jpg", "w": 1512, "h": 2016}]
    im = st.load("phone/IMG_1.jpg")
    assert max(im.size) == imglib.MAX_WORK_SIDE and im.size[0] < im.size[1]  # shrunk, and turned upright
    # orientation 6 turns the stored top-left corner into the top-right one
    assert im.getpixel((im.width - 3, 3))[0] > 240 and im.getpixel((3, 3))[1] > 40  # red there, noise grey here
    assert st.palette("phone/IMG_1.jpg") == []  # a photo has no sensible colours to recolour


def test_upload_limits(tmp_path, monkeypatch):
    st = _store(tmp_path)
    with pytest.raises(ValueError, match="too large"):
        st.save_upload("a.png", b"\0" * (imglib.MAX_UPLOAD_BYTES + 1))
    monkeypatch.setattr(imglib, "MAX_IMAGE_PIXELS", 1000)
    with pytest.raises(ValueError, match="megapixels"):
        st.save_upload("big.png", _png_bytes(Image.new("RGBA", (40, 40))))
    assert st.save_upload("ok.png", _png_bytes(Image.new("RGBA", (30, 30)))) == "ok.png"
    # an over-limit file dropped into the folder is ignored, never decoded
    (tmp_path / "images" / "dropped.png").write_bytes(_png_bytes(Image.new("RGBA", (40, 40))))
    assert st.load("dropped.png") is None


def test_image_cache_is_bounded(tmp_path, monkeypatch):
    st = _store(tmp_path)
    monkeypatch.setattr(imglib, "MAX_CACHE_BYTES", 3 * 100 * 100 * 4)
    for i in range(10):
        (tmp_path / "images" / f"{i}.png").write_bytes(_png_bytes(Image.new("RGBA", (100, 100), (i, 0, 0, 255))))
        assert st.load(f"{i}.png") is not None
    assert st._cache_bytes <= 3 * 100 * 100 * 4 and len(st._cache) <= 3


def test_recolor_without_mapping_matches_the_per_colour_path():
    rnd = random.Random(5)
    im = Image.new("RGBA", (20, 20))
    im.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256), rnd.choice([0, 60, 127, 128, 200, 255]))
                for _ in range(400)])
    for crisp in (True, False):
        # a rule that matches no pixel takes the slow path and must give the same image as the bulk path
        slow = imglib.recolor(im, {"#010203": "#040506"}, 0, crisp)
        assert imglib.recolor(im, {}, 40, crisp).tobytes() == slow.tobytes()


def test_install_folder_never_overwrites(tmp_path):
    st = _store(tmp_path)
    src = PKG_DIR / "icons" / "weather"
    assert st.install_folder(src, "weather") == (16, 0)
    custom = _png_bytes(Image.new("RGBA", (16, 16), (1, 1, 1, 255)))
    (st.root / "weather" / "sunny.png").write_bytes(custom)
    assert st.install_folder(src, "weather") == (0, 0)
    assert (st.root / "weather" / "sunny.png").read_bytes() == custom


def test_install_upgrades_only_untouched_old_bundled_icons(tmp_path, monkeypatch):
    st = _store(tmp_path)
    src = PKG_DIR / "icons" / "weather"
    st.install_folder(src, "weather")
    old = _png_bytes(Image.new("RGBA", (16, 16), (9, 9, 9, 255)))
    import hashlib
    monkeypatch.setattr(imglib, "SUPERSEDED_BUNDLED_ICONS", frozenset({hashlib.sha256(old).hexdigest()}))
    (st.root / "weather" / "rainy.png").write_bytes(old)                                             # untouched old copy
    (st.root / "weather" / "sunny.png").write_bytes(_png_bytes(Image.new("RGBA", (16, 16), (1, 1, 1, 255))))  # user edit
    assert st.install_folder(src, "weather") == (0, 1)
    assert (st.root / "weather" / "rainy.png").read_bytes() == (src / "rainy.png").read_bytes()
    assert (st.root / "weather" / "sunny.png").read_bytes() != (src / "sunny.png").read_bytes()
    assert st.install_folder(src, "weather") == (0, 0)


def test_superseded_hashes_are_not_the_current_icons():
    import hashlib
    current = {hashlib.sha256(f.read_bytes()).hexdigest() for f in (PKG_DIR / "icons" / "weather").glob("*.png")}
    assert len(imglib.SUPERSEDED_BUNDLED_ICONS) == 16 and not (current & imglib.SUPERSEDED_BUNDLED_ICONS)


def test_bundled_weather_icons_use_role_colours_only():
    roles = {tuple(imglib.hex_to_rgb(c)) for c in imglib.WEATHER_ROLES.values()}
    files = sorted((PKG_DIR / "icons" / "weather").glob("*.png"))
    assert len(files) == 16
    for f in files:
        im = Image.open(f).convert("RGBA")
        assert im.size == (16, 16), f.name
        colours = {(r, g, b) for _n, (r, g, b, a) in im.getcolors(256) if a == 255}
        assert colours <= roles, (f.name, colours - roles)
        assert all(a in (0, 255) for _n, (_r, _g, _b, a) in im.getcolors(256)), f.name


def test_normalize_image_layer():
    f = model.normalize_frame({"layers": [{
        "type": "image", "path": "weather/sunny.png", "x": "5", "y": -3, "scale": 99, "tolerance": 999,
        "recolor": {"#FFC800": "#00ff00", "#112233": "#112233", "bad": "#000000", "#ffffff": "nope"},
    }]}, W, H)
    lay = f["layers"][0]
    assert lay["type"] == "image" and lay["scale"] == 16 and lay["tolerance"] == 255
    assert lay["x"] == 5 and lay["y"] == -3
    assert lay["recolor"] == {"#ffc800": "#00ff00"}  # identity, malformed and bad targets dropped
    many = {f"#{i:06x}": f"#ff{i:04x}" for i in range(1, 80)}
    lay = model.normalize_frame({"layers": [{"type": "image", "path": "a.png", "recolor": many}]}, W, H)["layers"][0]
    assert len(lay["recolor"]) <= 32


def _image_frame(**kw):
    layer = {"type": "image", "path": "weather/sunny.png", "x": 4, "y": 2, **kw}
    return model.normalize_frame({"layers": [layer]}, W, H)


def test_image_layer_renders_recolors_and_scales(reg, tmp_path):
    st = _store(tmp_path)
    st.install_folder(PKG_DIR / "icons" / "weather", "weather")
    base, _ = renderer.render_frame(_image_frame(), {}, reg, SIZE, st)
    sun = imglib.hex_to_rgb(imglib.WEATHER_ROLES["sun"])
    assert sun in set(base.get_flattened_data())
    green, boxes = renderer.render_frame(
        _image_frame(recolor={imglib.WEATHER_ROLES["sun"]: "#00ff00"}), {}, reg, SIZE, st)
    assert sun not in set(green.get_flattened_data()) and (0, 255, 0) in set(green.get_flattened_data())
    big, boxes = renderer.render_frame(_image_frame(scale=3), {}, reg, SIZE, st)
    assert list(boxes.values()) == [[4, 2, 48, 48]]


def test_image_layer_fallback_and_warnings(reg, tmp_path):
    st = _store(tmp_path)
    st.install_folder(PKG_DIR / "icons" / "weather", "weather")
    frame = _image_frame(path="weather/nope.png", fallback="weather/unknown.png")
    warn, used = {}, {}
    img, _ = renderer.render_frame(frame, {}, reg, SIZE, st, warn, used)
    lid = frame["layers"][0]["id"]
    assert "fallback" in warn[lid] and used[lid] == "weather/unknown.png"
    assert len(set(img.get_flattened_data())) > 1
    frame = _image_frame(path="weather/nope.png", fallback="")
    warn, used = {}, {}
    img, boxes = renderer.render_frame(frame, {}, reg, SIZE, st, warn, used)
    assert "left out" in warn[frame["layers"][0]["id"]] and not boxes and not used
    assert set(img.get_flattened_data()) == {(0, 0, 0)}
    # resolved (templated) path overrides the stored one
    frame = _image_frame(path="weather/{{ x }}.png")
    img, _ = renderer.render_frame(frame, {frame["layers"][0]["id"]: "weather/sunny.png"}, reg, SIZE, st)
    assert len(set(img.get_flattened_data())) > 1
    # no store at all: nothing drawn, no crash
    img, _ = renderer.render_frame(_image_frame(), {}, reg, SIZE)
    assert set(img.get_flattened_data()) == {(0, 0, 0)}


# ---------------------------------------------------------------- playlist library
def test_library_migrates_legacy_single_playlist():
    legacy = model.default_playlist(W, H)
    legacy["frames"][0]["name"] = "My frame"
    lib = model.normalize_library(legacy, W, H)
    assert lib["version"] == 2 and len(lib["playlists"]) == 1
    only = lib["playlists"][0]
    assert only["name"] == "Default" and only["playlist"]["frames"][0]["name"] == "My frame"


def test_library_empty_or_garbage_gives_one_default():
    for raw in (None, {}, [], "x", {"playlists": []}, {"playlists": ["x", 5, None]}, {"frames": []}):
        lib = model.normalize_library(raw, W, H)
        assert len(lib["playlists"]) == 1 and lib["playlists"][0]["name"] == "Default", raw
        assert lib["playlists"][0]["playlist"]["frames"]


def test_library_names_ids_unique_and_cleaned():
    raw = {"playlists": [
        {"id": "same", "name": "Night", "playlist": {}},
        {"id": "same", "name": "night", "playlist": {}},
        {"name": "  Night  ", "playlist": {}},
        {"name": "", "playlist": {}},
        {"name": "x" * 200, "playlist": {}},
    ]}
    lib = model.normalize_library(raw, W, H)
    names = [p["name"] for p in lib["playlists"]]
    ids = [p["id"] for p in lib["playlists"]]
    assert len(set(n.casefold() for n in names)) == len(names) == 5
    assert names[0] == "Night" and names[1] == "night 2" and names[2] == "Night 3"
    assert len(set(ids)) == 5 and all(len(n) <= 60 for n in names)


def test_library_limit_and_roundtrip():
    raw = {"playlists": [{"name": f"P{i}", "playlist": {}} for i in range(80)]}
    lib = model.normalize_library(raw, W, H)
    assert len(lib["playlists"]) == model.MAX_PLAYLISTS
    again = model.normalize_library(lib, W, H)
    assert again == lib


def test_find_playlist_by_id_then_name():
    lib = model.normalize_library({"playlists": [
        {"id": "aaa", "name": "Day", "playlist": {}}, {"id": "bbb", "name": "Night", "playlist": {}}]}, W, H)
    assert model.find_playlist(lib, "bbb")["name"] == "Night"
    assert model.find_playlist(lib, " night ")["id"] == "bbb"
    for bad in ("nope", "", None, 3):
        assert model.find_playlist(lib, bad) is None


def test_unique_name():
    assert model.unique_name("A", ["B"]) == "A"
    assert model.unique_name("A", ["a", "A 2"]) == "A 3"


# ---------------------------------------------------------------- image sizing
def test_target_size_modes():
    ts = imglib.target_size
    assert ts(16, 16, "scale", 3, 0, 0) == (48, 48)
    assert ts(16, 8, "scale", 1.5, 0, 0) == (24, 12)
    assert ts(100, 50, "scale", 0.5, 0, 0) == (50, 25)
    assert ts(100, 50, "width", 9, 32, 99) == (32, 16)      # height follows
    assert ts(100, 50, "height", 9, 99, 10) == (20, 10)     # width follows
    assert ts(100, 50, "exact", 9, 30, 40) == (30, 40)      # may stretch
    assert ts(3, 3, "scale", 0.05, 0, 0) == (1, 1)          # never 0
    assert ts(500, 500, "scale", 16, 0, 0) == (imglib.MAX_TARGET_SIDE,) * 2
    assert ts(10, 10, "bogus", 2, 0, 0) == (20, 20)         # unknown mode behaves as scale


def test_resize_crisp_makes_no_new_colours_and_smooth_blends():
    im = Image.new("RGBA", (8, 8), (255, 0, 0, 255))
    for y in range(8):
        for x in range(4, 8):
            im.putpixel((x, y), (0, 0, 255, 255))
    crisp = imglib.resize_image(im, (12, 12), smooth=False)
    assert {p[:3] for p in crisp.get_flattened_data()} == {(255, 0, 0), (0, 0, 255)}
    smooth = imglib.resize_image(im, (12, 12), smooth=True)
    assert len({p[:3] for p in smooth.get_flattened_data()}) > 2          # blended edge between the halves
    assert imglib.resize_image(im, im.size, smooth=True) is im  # same size: untouched


def test_resize_smooth_alpha_stays_binary_and_edges_are_not_dark():
    im = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
    for y in range(5, 15):
        for x in range(5, 15):
            im.putpixel((x, y), (255, 200, 0, 255))
    out = imglib.resize_image(im, (7, 7), smooth=True)
    assert {p[3] for p in out.get_flattened_data()} <= {0, 255}
    opaque = [p[:3] for p in out.get_flattened_data() if p[3] == 255]
    assert opaque and all(r == 255 and 195 <= g <= 205 and b == 0 for r, g, b in opaque)  # no dark fringe, no ringing


def test_normalize_image_fit_fields():
    lay = model.normalize_frame({"layers": [{"type": "image", "path": "a.png", "fit": "width", "w": 40,
                                             "h": 99999, "scale": 2.456, "resize": "smooth"}]}, W, H)["layers"][0]
    assert (lay["fit"], lay["w"], lay["h"], lay["scale"], lay["resize"]) == ("width", 40, 1024, 2.46, "smooth")
    lay = model.normalize_frame({"layers": [{"type": "image", "path": "a.png", "fit": "nope", "scale": "x",
                                             "resize": 5, "w": -3}]}, W, H)["layers"][0]
    assert (lay["fit"], lay["scale"], lay["resize"], lay["w"]) == ("scale", 1, "crisp", 1)
    lay = model.normalize_frame({"layers": [{"type": "image", "path": "a.png", "scale": float("nan")}]}, W, H)["layers"][0]
    assert lay["scale"] == 1
    old = model.normalize_frame({"layers": [{"type": "image", "path": "a.png", "scale": 4}]}, W, H)["layers"][0]
    assert old["fit"] == "scale" and old["scale"] == 4 and old["resize"] == "crisp"  # layers saved before this feature


def test_image_layer_far_from_origin_is_visible(reg, tmp_path):
    # the layer canvas must be as big as the display, not as big as the image
    st = _store(tmp_path)
    st.install_folder(PKG_DIR / "icons" / "weather", "weather")
    sun = imglib.hex_to_rgb(imglib.WEATHER_ROLES["sun"])
    img, boxes = renderer.render_frame(_image_frame(x=90, y=40), {}, reg, SIZE, st)
    assert list(boxes.values()) == [[90, 40, 16, 16]]
    xs = [i % W for i, px in enumerate(img.get_flattened_data()) if px == sun]
    ys = [i // W for i, px in enumerate(img.get_flattened_data()) if px == sun]
    assert xs and 90 <= min(xs) and max(xs) < 106 and 40 <= min(ys) and max(ys) < 56


def test_image_layer_fit_width_and_fractional_scale(reg, tmp_path):
    st = _store(tmp_path)
    st.install_folder(PKG_DIR / "icons" / "weather", "weather")
    _img, boxes = renderer.render_frame(_image_frame(fit="width", w=40), {}, reg, SIZE, st)
    assert list(boxes.values()) == [[4, 2, 40, 40]]
    _img, boxes = renderer.render_frame(_image_frame(scale=1.5), {}, reg, SIZE, st)
    assert list(boxes.values()) == [[4, 2, 24, 24]]
    img, boxes = renderer.render_frame(_image_frame(fit="exact", w=30, h=10, resize="smooth"), {}, reg, SIZE, st)
    assert list(boxes.values()) == [[4, 2, 30, 10]] and len(set(img.get_flattened_data())) > 1
    # recolouring happens before resizing, so the new colour survives a smooth resize of flat art
    green, _ = renderer.render_frame(
        _image_frame(fit="width", w=32, resize="smooth", recolor={imglib.WEATHER_ROLES["sun"]: "#00ff00"}), {}, reg, SIZE, st)
    assert (0, 255, 0) in set(green.get_flattened_data())


# ---------------------------------------------------------------- Material icons
import json as _json  # noqa: E402

from led_playlist_core import mdi as mdilib  # noqa: E402
from led_playlist_core import svgpath  # noqa: E402

SQUARE = "M4 4H20V20H4Z"
SQUARE_HOLE = "M2 2H22V22H2Z M8 8V16H16V8Z"          # inner square wound the other way: a hole
SQUARE_OVERLAP = "M2 2H22V22H2Z M8 8H16V16H8Z"       # same winding: nonzero keeps it filled (even-odd would not)
CIRCLE = "M12 2A10 10 0 1 1 12 22A10 10 0 1 1 12 2Z"


def test_svgpath_parses_commands_relative_and_implicit():
    assert svgpath.parse_path(SQUARE) == [[(4, 4), (20, 4), (20, 20), (4, 20)]]
    assert svgpath.parse_path("m4 4h16v16h-16z") == svgpath.parse_path(SQUARE)
    assert svgpath.parse_path("M4 4 20 4 20 20 4 20Z") == svgpath.parse_path(SQUARE)      # implicit lineto
    assert svgpath.parse_path("M4,4L20,4L20,20L4,20Z") == svgpath.parse_path(SQUARE)
    assert len(svgpath.parse_path(SQUARE_HOLE)) == 2
    curves = svgpath.parse_path("M4 12C4 4 20 4 20 12S4 20 4 12Q12 22 20 12T4 12Z")
    assert len(curves) == 1 and len(curves[0]) > 40


def test_svgpath_arcs_including_compact_flags():
    a = svgpath.parse_path("M12 2a10 10 0 1 1 0 20a10 10 0 1 1 0-20Z")
    b = svgpath.parse_path("M12 2a10 10 0 11 0 20a10 10 0 11 0-20Z")                      # flags glued: "11"
    assert len(a) == 1 and len(a[0]) > 20 and a == b
    assert all(abs(((x - 12) ** 2 + (y - 12) ** 2) ** 0.5 - 10) < 0.05 for x, y in a[0])


def test_svgpath_rejects_garbage():
    for bad in ("M4 4X5 5", "M4 4L", "M4 4A1 1 0 2 1 5 5", "M a b"):
        with pytest.raises(svgpath.PathError):
            svgpath.parse_path(bad)
    assert svgpath.parse_path("") == [] and svgpath.parse_path("M4 4L5 5Z") == []          # nothing to fill


def test_svgpath_fill_rules():
    cov = svgpath.coverage(svgpath.parse_path(SQUARE), 24)
    assert cov[12][12] == pytest.approx(1.0) and cov[2][2] == 0 and cov[4][4] == pytest.approx(1.0) and cov[3][4] == 0
    hole = svgpath.coverage(svgpath.parse_path(SQUARE_HOLE), 24)
    assert hole[12][12] == 0 and hole[4][4] == pytest.approx(1.0)                          # ring filled, centre empty
    union = svgpath.coverage(svgpath.parse_path(SQUARE_OVERLAP), 24)
    assert union[12][12] == pytest.approx(1.0)                                              # nonzero, not even-odd


def test_svgpath_circle_area_and_antialiasing():
    import math
    cov = svgpath.coverage(svgpath.parse_path(CIRCLE), 48)
    area = sum(map(sum, cov)) / (2.0 ** 2)                                                  # 48 px for 24 units
    assert area == pytest.approx(math.pi * 100, rel=0.01)
    assert any(0.05 < v < 0.95 for row in cov for v in row)                                 # partial pixels on the rim


def test_svgpath_rasterize_mask():
    m = svgpath.rasterize(SQUARE, 24)
    assert m.mode == "L" and m.size == (24, 24) and m.getpixel((12, 12)) == 255 and m.getpixel((1, 1)) == 0
    assert svgpath.rasterize(SQUARE, 24) is m                                               # cached
    with pytest.raises(svgpath.PathError):
        svgpath.rasterize("M1 1Q", 16)


def _mdi_store(tmp_path):
    root = tmp_path / "mdi"
    root.mkdir()
    (root / "iconMetadata.json").write_text(_json.dumps(
        {"version": "x", "parts": [{"file": "aaa"}, {"start": "m", "file": "bbb"}]}))
    (root / "aaa.json").write_text(_json.dumps({"account": SQUARE, "help-circle-outline": CIRCLE, "zebra": SQUARE_HOLE}))
    (root / "bbb.json").write_text(_json.dumps({"motion": SQUARE, "weather-sunny": CIRCLE, "weather-night": SQUARE}))
    (root / "iconList.json").write_text(_json.dumps([
        {"name": "account", "keywords": ["person", "user"]},
        {"name": "weather-sunny", "keywords": ["day", "sun"]},
        {"name": "weather-night", "keywords": ["moon"]},
        {"name": "motion", "keywords": ["move"]},
        {"name": "help-circle-outline", "keywords": ["question"]},
    ]))
    return mdilib.MdiIcons(root)


def test_mdi_name_normalisation():
    assert mdilib.normalize_name("mdi:Weather-Sunny") == "weather-sunny"
    assert mdilib.normalize_name("  account ") == "account"
    for bad in ("", "  ", None, 5, "../etc/passwd", "a b", "mdi:", "-x", "x" * 200, "a/b"):
        assert mdilib.normalize_name(bad) is None, bad


def test_mdi_lookup_search_and_failures(tmp_path):
    st = _mdi_store(tmp_path)
    assert st.available and st.path("mdi:account") == SQUARE and st.path("WEATHER-SUNNY") == CIRCLE
    assert st.path("nope") is None and st.path("../x") is None and st.path(None) is None
    names = [i["name"] for i in st.search("weather")]
    assert set(names) == {"weather-sunny", "weather-night"}
    assert [i["name"] for i in st.search("moon")] == ["weather-night"]                      # keyword hit
    assert [i["name"] for i in st.search("weather sun")] == ["weather-sunny"]               # every word must match
    assert st.search("") == [] and st.search("zzzz") == []
    assert st.search("mdi:account")[0]["path"] == SQUARE
    assert [i["name"] for i in st.search("weather-sunny")][0] == "weather-sunny"            # exact name ranks first


def test_mdi_survives_a_chunk_layout_it_does_not_expect(tmp_path):
    st = _mdi_store(tmp_path)
    assert st.path("zebra") == SQUARE_HOLE        # alphabetically it lives in the "m..." chunk, but is in the first
    missing = mdilib.MdiIcons(tmp_path / "does-not-exist")
    assert not missing.available and missing.path("account") is None and missing.search("a") == []
    assert not mdilib.MdiIcons(None).available
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "iconMetadata.json").write_text("{not json")
    assert not mdilib.MdiIcons(tmp_path / "broken").available


def _icon_frame(**kw):
    layer = {"type": "icon", "icon": "mdi:weather-sunny", "size": 24, "x": 2, "y": 3, "color": "#00ff00", **kw}
    return model.normalize_frame({"layers": [layer]}, W, H)


def test_normalize_icon_layer():
    lay = model.normalize_frame({"layers": [{"type": "icon", "icon": "mdi:x" * 100, "size": 9999, "color": "nope",
                                             "x": "5", "y": -2}]}, W, H)["layers"][0]
    assert lay["type"] == "icon" and lay["size"] == 256 and lay["color"] == "#ffffff"
    assert lay["x"] == 5 and lay["y"] == -2 and lay["antialias"] is True and len(lay["icon"]) <= 300
    assert model.normalize_frame({"layers": [{"type": "icon", "size": 1}]}, W, H)["layers"][0]["size"] == 6
    assert model.normalize_frame({"layers": [{"type": "icon"}]}, W, H)["layers"][0]["fallback"] == "mdi:help-circle-outline"


def test_icon_layer_renders_colour_box_and_crisp(reg, tmp_path):
    st = _mdi_store(tmp_path)
    img, boxes = renderer.render_frame(_icon_frame(antialias=False), {}, reg, SIZE, None, None, None, st)
    assert list(boxes.values()) == [[2, 3, 24, 24]]
    assert set(img.get_flattened_data()) == {(0, 0, 0), (0, 255, 0)}                       # crisp: no blended colours
    soft, _ = renderer.render_frame(_icon_frame(antialias=True), {}, reg, SIZE, None, None, None, st)
    assert len(set(soft.get_flattened_data())) > 2                                          # rim pixels are blended
    assert img.getpixel((2 + 12, 3 + 12)) == (0, 255, 0) and img.getpixel((0, 0)) == (0, 0, 0)


def test_icon_layer_fallback_missing_and_template(reg, tmp_path):
    st = _mdi_store(tmp_path)
    frame = _icon_frame(icon="mdi:does-not-exist", fallback="mdi:account")
    lid = frame["layers"][0]["id"]
    warn, used = {}, {}
    img, boxes = renderer.render_frame(frame, {}, reg, SIZE, None, warn, used, st)
    assert "fallback" in warn[lid] and used[lid] == "mdi:account" and boxes
    warn, used = {}, {}
    img, boxes = renderer.render_frame(_icon_frame(icon="mdi:nope", fallback="mdi:nope-too"), {}, reg, SIZE, None, warn, used, st)
    assert "left out" in list(warn.values())[0] and not boxes and not used
    assert set(img.get_flattened_data()) == {(0, 0, 0)}
    frame = _icon_frame(icon="{{ x }}")                                                       # resolved text wins
    img, _ = renderer.render_frame(frame, {frame["layers"][0]["id"]: "weather-night"}, reg, SIZE, None, None, None, st)
    assert (0, 255, 0) in set(img.get_flattened_data())
    img, boxes = renderer.render_frame(_icon_frame(), {}, reg, SIZE)                          # no store: nothing, no crash
    assert not boxes
    warn = {}
    renderer.render_frame(_icon_frame(), {}, reg, SIZE, None, warn, None, mdilib.MdiIcons(None))
    assert "not available" in list(warn.values())[0]


def test_every_real_icon_parses_if_ha_data_is_around():
    real = PKG_DIR.parent.parent / "dev" / "data" / "mdi"
    if not (real / "iconMetadata.json").exists():
        pytest.skip("copy hass_frontend/static/mdi to dev/data/mdi to run this check")
    st = mdilib.MdiIcons(real)
    st.path("zzz-none")  # forces the full scan
    assert len(st._everything) > 7000
    for path in st._everything.values():
        svgpath.parse_path(path)
