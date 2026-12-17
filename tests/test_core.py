import base64
import io
import random
import struct

import pytest
from PIL import Image

from led_playlist_core import encoding, fonts, model, renderer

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
