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
    (st.root / "big.png").write_bytes(_png_bytes(Image.new("RGBA", (600, 4))))
    (st.root / "broken.png").write_bytes(b"not a png")
    assert st.load("big.png") is None and st.load("broken.png") is None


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
                       ("x.png", good * 100000), ("", good), ("a/../b.png", good)]:
        with pytest.raises(ValueError):
            st.save_upload(name, data)
    with pytest.raises(ValueError):
        st.save_upload("huge.png", _png_bytes(Image.new("RGBA", (600, 2))))
    assert not (tmp_path / "x.png").exists()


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
