"""Browser tests of the editor, run against dev/server.py with a throwaway data folder.

    .venv-test/bin/pip install playwright && .venv-test/bin/playwright install chromium
    .venv-test/bin/pytest tests/test_ui.py

Skipped when Playwright is not installed.
"""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

ROOT = Path(__file__).parent.parent


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def server(tmp_path):
    port = _free_port()
    proc = subprocess.Popen([sys.executable, "-B", str(ROOT / "dev" / "server.py"), str(port)],
                            env={**os.environ, "LED_PLAYLIST_DEV_DATA": str(tmp_path)})
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60  # the first start compiles the renderer's imports, which can be slow
    while True:
        try:
            urllib.request.urlopen(url, timeout=1)
            break
        except OSError:
            assert proc.poll() is None and time.monotonic() < deadline, "the dev server did not start"
            time.sleep(0.1)
    yield url
    proc.terminate()
    proc.wait(10)


def ws(url, type_, **payload):
    req = urllib.request.Request(url + "/ws", json.dumps({"type": "led_playlist/" + type_, **payload}).encode())
    body = json.load(urllib.request.urlopen(req))
    assert "error" not in body, body
    return body["result"]


def text_layer(i, text, y):
    return {"id": f"t{i}{y}", "type": "text", "name": f"Text {y}", "visible": True, "text": text, "x": 0, "y": y, "w": 60}


def seed(url, frames=3):
    playlist = {"version": 1, "groups": [], "frames": [
        {"id": f"frame{i}", "name": f"Frame {i + 1}", "duration_ms": 1000, "background": "#000000",
         "layers": [text_layer(i, f"A{i}", 0), text_layer(i, f"B{i}", 32)]} for i in range(frames)]}
    pid = ws(url, "get", entry_id="dev")["playlist_id"]
    ws(url, "save", entry_id="dev", playlist_id=pid, playlist=playlist)


class Editor:
    def __init__(self, page):
        self.page = page
        self.panel = page.locator("led-playlist-panel")
        self.frames = self.panel.locator("#frames .frame")
        self.layers = self.panel.locator("#layerList .layer")

    def js(self, body):
        """Run `body` with `el` = the panel element."""
        return self.page.evaluate(f"async () => {{ const el = document.querySelector('led-playlist-panel'); {body} }}")

    def ready(self):
        self.page.wait_for_function(
            "() => { const el = document.querySelector('led-playlist-panel'); const n = el?.playlist?.frames.length;"
            " return n && [...el.shadowRoot.querySelectorAll('#frames img')].filter(i => i.complete && i.naturalWidth).length === n"
            " && Object.keys(el.boxes).length > 0; }")

    def field(self, scope, key):
        return self.panel.locator(f'[data-scope="{scope}"][data-k="{key}"]')

    def pixel(self, x, y):
        """Screen position of the middle of LED (x, y)."""
        box = self.panel.locator("#cv").bounding_box()
        return box["x"] + (x + 0.5) * box["width"] / 128, box["y"] + (y + 0.5) * box["height"] / 64

    def saved(self, url):
        return ws(url, "get", entry_id="dev")["playlist"]


@pytest.fixture
def editor(browser, server):
    seed(server)
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and "favicon" not in m.text and "404" not in m.text and errors.append(m.text))
    page.on("dialog", lambda d: d.accept())
    page.goto(server)
    ed = Editor(page)
    ed.url = server
    ed.ready()
    yield ed
    context.close()
    assert not errors


def test_loads_and_switches_frames(editor):
    expect(editor.frames).to_have_count(3)
    expect(editor.field("frame", "name")).to_have_value("Frame 1")
    editor.frames.nth(2).click()
    expect(editor.field("frame", "name")).to_have_value("Frame 3")
    expect(editor.field("layer", "text")).to_have_value("A2")  # the first text layer in the array
    editor.layers.nth(0).locator(".nm").click()  # the list is top first
    expect(editor.field("layer", "text")).to_have_value("B2")


def test_rename_undo_redo(editor):
    name = editor.field("frame", "name")
    name.fill("Intro")
    expect(editor.frames.nth(0)).to_contain_text("Intro")
    expect(editor.panel.locator("#save")).to_have_text("Save *")
    editor.panel.locator("#undo").click()
    expect(editor.frames.nth(0)).to_contain_text("Frame 1")
    expect(name).to_have_value("Frame 1")
    editor.panel.locator("#redo").click()
    expect(name).to_have_value("Intro")


def test_frame_buttons_and_save(editor):
    p = editor.panel
    p.locator("#dupFrame").click()
    expect(editor.frames).to_have_count(4)
    expect(editor.field("frame", "name")).to_have_value("Frame 1 copy")
    p.locator("#frameDown").click()
    expect(editor.frames.nth(2)).to_contain_text("Frame 1 copy")
    p.locator("#delFrame").click()
    expect(editor.frames).to_have_count(3)
    p.locator("#addFrame").click()
    expect(editor.frames).to_have_count(4)
    p.locator("#save").click()
    expect(p.locator("#save")).to_have_text("Save")
    assert len(editor.saved(editor.url)["frames"]) == 4


def test_repeat_group(editor):
    p = editor.panel
    p.locator('[data-act="group"]').click()  # default range: this frame and the next
    expect(editor.frames.nth(1).locator(".rep")).to_contain_text("2")
    expect(p.locator("#loopInfo")).to_contain_text("loop 5.0 s")
    editor.field("group", "times").fill("3")
    expect(p.locator("#loopInfo")).to_contain_text("loop 7.0 s")
    p.locator('[data-act="ungroup"]').click()
    expect(editor.frames.locator(".rep")).to_have_count(0)


def test_layers(editor):
    p = editor.panel
    expect(editor.layers).to_have_count(2)
    p.locator("#addText").click()
    expect(editor.layers).to_have_count(3)
    expect(editor.field("layer", "text")).to_have_value("Hello")
    expect(p.locator("#tplout")).to_contain_text("")
    editor.layers.nth(0).locator('[data-act="dup"]').click()
    expect(editor.layers).to_have_count(4)
    editor.layers.nth(0).locator('[data-act="del"]').click()
    expect(editor.layers).to_have_count(3)
    for button, kind in (("#addPixels", "Pixel layer"), ("#addImage", "Image layer"), ("#addIcon", "Icon layer")):
        p.locator(button).click()
        expect(p.locator("#layerProps h4").first).to_have_text(kind)


def test_template_feedback(editor):
    editor.field("layer", "text").fill("{{ states('sensor.outdoor_temp') }}")
    expect(editor.panel.locator("#tplout")).to_contain_text("Renders now as: 21.37")


def test_paint_is_saved(editor):
    p = editor.panel
    p.locator("#addPixels").click()
    x, y = editor.pixel(100, 50)
    editor.page.mouse.click(x, y)
    p.locator("#save").click()
    expect(p.locator("#save")).to_have_text("Save")
    layer = editor.saved(editor.url)["frames"][0]["layers"][-1]
    assert layer["type"] == "pixels"
    colour = editor.page.evaluate("""async (src) => { const i = new Image(); i.src = src; await i.decode();
        const c = document.createElement('canvas'); c.width = 128; c.height = 64; const x = c.getContext('2d');
        x.drawImage(i, 0, 0); return [...x.getImageData(100, 50, 1, 1).data]; }""", layer["png"])
    assert colour == [255, 255, 255, 255]


def test_drag_moves_a_layer(editor):
    editor.panel.locator('[data-tool="move"]').click()
    editor.page.mouse.move(*editor.pixel(3, 4))
    editor.page.mouse.down()
    editor.page.mouse.move(*editor.pixel(23, 4), steps=10)
    editor.page.mouse.up()
    expect(editor.field("layer", "x")).to_have_value("20")


def test_player(editor):
    p = editor.panel
    p.locator("#play").click()
    expect(p.locator("#playInfo")).to_contain_text("Frame 1/3")
    p.locator("#playToggle").click()
    p.locator("#playNext").click()
    expect(p.locator("#playInfo")).to_contain_text("Frame 2/3")
    p.locator("#playStep").click()  # the frames are still ones: a picture each
    expect(p.locator("#playInfo")).to_contain_text("Frame 3/3")
    editor.page.keyboard.press(",")
    expect(p.locator("#playInfo")).to_contain_text("Frame 2/3")
    p.locator("#playSeek").fill("2500")
    expect(p.locator("#playInfo")).to_contain_text("Frame 3/3")
    expect(p.locator("#playTime")).to_have_text("2.50 s")
    p.locator("#playClose").click()
    expect(p.locator("#playDlg")).to_be_hidden()


def test_player_steps_through_the_images_of_a_moving_frame(editor):
    p = editor.panel
    editor.field("motion", "mode").select_option("slide")
    p.locator("#play").click()
    expect(p.locator("#playInfo")).to_contain_text("image 1/")
    p.locator("#playStep").click()
    expect(p.locator("#playToggle")).to_have_text("Play")  # stepping pauses
    p.locator("#playSeek").fill("0")
    expect(p.locator("#playInfo")).to_contain_text("image 1/")
    p.locator("#playStep").click()
    expect(p.locator("#playInfo")).to_contain_text("image 2/")
    expect(p.locator("#playTime")).to_have_text("0.05 s")


def test_playlists_dialog(editor):
    p = editor.panel
    p.locator("#plBtn").click()
    p.locator("#plNew").fill("Night")
    p.locator("#plAdd").click()
    expect(p.locator("#plsel option:checked")).to_contain_text("Night")
    expect(editor.frames).to_have_count(1)
    p.locator("#plBtn").click()
    p.locator('#plDlg [data-pl="del"]').nth(1).click()
    p.locator('#plDlg [data-pl="del"]').nth(1).click()
    expect(p.locator("#plsel option")).to_have_count(1)


def test_images_fonts_and_gif_import(editor, tmp_path):
    from PIL import Image

    p = editor.panel
    p.locator("#imagesBtn").click()
    p.locator("#imgWeather").click()
    expect(p.locator("#iMsg")).to_contain_text("Installed")
    p.locator("#iClose").click()
    p.locator("#fontsBtn").click()
    expect(p.locator("#fontDlg h3")).to_have_text("Fonts")
    p.locator("#fClose").click()

    gif = tmp_path / "blink.gif"
    a, b = (Image.new("RGB", (64, 32), c) for c in ("red", "blue"))
    a.save(gif, save_all=True, append_images=[b], duration=100)
    p.locator("#gifBtn").click()
    p.locator("#gifFile").set_input_files(str(gif))
    expect(p.locator("#gifInfo")).to_contain_text("Result: 2 frame(s)")
    p.locator("#gifAdd").click()
    expect(p.locator("#plsel option:checked")).to_contain_text("blink")
    expect(editor.frames).to_have_count(2)


def test_unsaved_edits_survive_leaving_the_panel(editor):
    editor.field("frame", "name").fill("Kept")
    editor.js("""const hass = el.hass_ ?? el._hass, next = document.createElement('led-playlist-panel');
        next.style.height = '100vh'; el.remove(); next.hass = hass; document.body.append(next);""")
    expect(editor.field("frame", "name")).to_have_value("Kept")
    expect(editor.panel.locator("#save")).to_have_text("Save *")


def test_card(editor):
    editor.panel.locator("#publish").click()
    expect(editor.panel.locator("#status")).to_contain_text("Published")
    editor.page.goto(editor.url + "/card")
    expect(editor.page.locator("led-playlist-card #info")).to_contain_text("/3")


# ---- things must not blink or freeze while the server answers
def slow(editor, ms=150):
    """Delay every server call, as a real Home Assistant does, and log the render requests."""
    editor.js(f"""const real = el.ws.bind(el); window.__log = []; window.__busy = 0;
        el.ws = async (type, data) => {{ window.__log.push(type); window.__busy++; window.__peak = Math.max(window.__peak || 0, window.__busy);
          await new Promise(r => setTimeout(r, {ms})); try {{ return await real(type, data); }} finally {{ window.__busy--; }} }};""")


def watch(editor):
    """Record, on every animation frame, what the eye would see disappear."""
    editor.js("""const root = el.shadowRoot; window.__seen = [];
        const tick = () => {
          window.__seen.push({ boxes: Object.keys(el.boxes).length, feedback: root.getElementById('tplout')?.textContent.length || 0,
            blank: [...root.querySelectorAll('#frames img')].filter(i => !i.getAttribute('src') || !i.complete || !i.naturalWidth).length });
          window.__watch = requestAnimationFrame(tick);
        };
        tick();""")


def seen(editor):
    return editor.js("cancelAnimationFrame(window.__watch); return window.__seen;")


def test_switching_frames_does_not_blink(editor):
    for i in (1, 0):  # both frames have been shown once, and have a line of template feedback
        editor.frames.nth(i).click()
        editor.field("layer", "text").fill("{{ 'T%d' }}" % i)
        expect(editor.panel.locator("#tplout")).to_contain_text(f"Renders now as: T{i}")
    slow(editor)
    watch(editor)
    editor.frames.nth(1).click()
    editor.page.wait_for_timeout(500)
    states = seen(editor)
    assert min(s["boxes"] for s in states) == 2
    assert min(s["feedback"] for s in states) > 0


def test_undo_keeps_the_thumbnails(editor):
    editor.field("frame", "name").fill("Intro")
    slow(editor)
    watch(editor)
    editor.panel.locator("#undo").click()
    editor.page.wait_for_timeout(700)
    states = seen(editor)
    assert max(s["blank"] for s in states) == 0
    assert min(s["boxes"] for s in states) == 2


def test_preview_follows_a_drag(editor):
    editor.panel.locator('[data-tool="move"]').click()
    slow(editor, 40)
    editor.page.mouse.move(*editor.pixel(3, 4))
    editor.page.mouse.down()
    for x in range(4, 44):
        editor.page.mouse.move(*editor.pixel(x, 4))
        editor.page.wait_for_timeout(16)
    during = editor.js("return window.__log.filter(t => t === 'render_frame').length;")
    peak = editor.js("return window.__peak;")
    editor.page.mouse.up()
    assert during >= 8
    assert peak == 1  # one request at a time, so that a slow server is not flooded
    expect(editor.field("layer", "x")).to_have_value("40")
    editor.page.wait_for_timeout(300)
    assert editor.js("return el.boxes[el.layerId][0];") == 40


def test_player_renders_several_frames_at_once(editor):
    slow(editor)
    editor.panel.locator("#play").click()
    expect(editor.panel.locator("#playInfo")).to_contain_text("Frame 1/3")
    assert editor.js("return window.__peak;") > 1


# ---- the property panels
def test_text_helpers(editor):
    p = editor.panel
    text = editor.field("layer", "text")
    text.fill("")
    p.locator('[data-snip^="{{ now().strftime(\'%H"]').click()
    expect(text).to_have_value("{{ now().strftime('%H:%M') }}")
    text.fill("hot")
    text.select_text()
    p.locator('[data-act="tagColor"]').click()
    expect(text).to_have_value("[c=#ff0000]hot[/c]")
    text.fill("")
    p.locator("#entPick").fill("sensor.power")
    p.locator('[data-act="insEnt"]').click()
    expect(p.locator("#tplout")).to_contain_text("Renders now as: 1234")


def test_layer_rows(editor):
    p = editor.panel
    editor.layers.nth(1).locator('[data-act="up"]').click()
    expect(editor.layers.nth(0)).to_contain_text("Text 0")
    editor.layers.nth(0).locator('[data-act="vis"]').click()
    expect(editor.layers.nth(0)).to_have_class("layer sel hidden")
    expect(p.locator("#undo")).to_be_enabled()


def test_image_layer_colours(editor):
    p = editor.panel
    p.locator("#imagesBtn").click()
    p.locator("#imgWeather").click()
    expect(p.locator("#iMsg")).to_contain_text("Installed")
    p.locator("#iClose").click()
    p.locator("#addImage").click()
    expect(p.locator("#tplout")).not_to_contain_text("Warning")
    expect(p.locator("#recolor .rc").first).to_be_visible()
    colours = p.locator("#recolor .rc").count()
    swatch = p.locator("#recolor input[type=color]").first
    swatch.fill("#123456")
    expect(swatch).to_have_value("#123456")
    assert editor.js("return Object.values(el.layer.recolor);") == ["#123456"]
    p.locator('[data-act="resetSrc"]').first.click()
    expect(swatch).not_to_have_value("#123456")
    p.locator('[data-act="addSrc"]').click()
    expect(p.locator("#recolor .rc")).to_have_count(colours + 1)
    p.locator('select[data-pick="path"]').select_option("weather/rainy.png")
    expect(editor.field("layer", "path")).to_have_value("weather/rainy.png")
    editor.field("layer", "fit").select_option("width")
    expect(editor.field("layer", "w")).to_be_visible()
    expect(p.locator("#imgsize")).to_contain_text("Drawn at")


def test_fields_follow_the_model(editor):
    editor.field("frame", "duration_s").fill("2.5")
    expect(editor.frames.nth(0)).to_contain_text("2.50s")
    editor.panel.locator('[data-act="allDur"]').click()
    expect(editor.frames.nth(2)).to_contain_text("2.50s")
    editor.panel.locator("#undo").click()
    editor.panel.locator("#undo").click()
    expect(editor.field("frame", "duration_s")).to_have_value("1")
    editor.field("layer", "antialias").check()
    editor.field("layer", "align").select_option("right")
    editor.frames.nth(1).click()
    expect(editor.field("layer", "antialias")).not_to_be_checked()
    expect(editor.field("layer", "align")).to_have_value("left")
    editor.frames.nth(0).click()
    expect(editor.field("layer", "antialias")).to_be_checked()
    expect(editor.field("layer", "align")).to_have_value("right")


def test_reorder_frames_by_dragging(editor):
    editor.frames.nth(0).drag_to(editor.frames.nth(2))
    expect(editor.frames.nth(2)).to_contain_text("Frame 1")


def test_icon_search(editor):
    editor.panel.locator("#addIcon").click()
    # the dev server has no Material Design Icons: stand in for that one call
    editor.js("""const real = el.ws.bind(el);
        el.ws = async (type, data) => type === 'icon_search' ? { icons: [{ name: 'home', path: 'M4 4H20V20H4Z' }] } : real(type, data);
        el.iconsAvailable = true; el.render();""")
    editor.panel.locator("#iconQ").fill("ho")
    assert editor.panel.locator('[data-icon="home"] path').bounding_box()["width"] > 0  # drawn, so a real SVG
    editor.panel.locator('[data-icon="home"]').click()
    expect(editor.field("layer", "icon")).to_have_value("mdi:home")


def test_touch_steppers_on_a_phone(editor):
    editor.page.set_viewport_size({"width": 390, "height": 844})
    x = editor.field("layer", "x")
    plus = x.locator("xpath=..").locator('.st[data-dir="1"]')
    plus.click()
    expect(x).to_have_value("1")
    editor.layers.nth(0).locator(".nm").click()  # another layer: its fields get their own buttons, once
    editor.layers.nth(1).locator(".nm").click()
    expect(x.locator("xpath=..").locator(".st")).to_have_count(2)
    expect(x).to_have_value("1")
    editor.field("frame", "duration_s").locator("xpath=..").locator('.st[data-dir="1"]').click()
    expect(editor.frames.nth(0)).to_contain_text("1.05s")
    assert editor.panel.locator(".stepper .stepper").count() == 0


def test_keyboard_shortcuts(editor):
    page, p = editor.page, editor.panel
    active = p.locator("#tools button.active[data-tool]")
    for key, tool in (("e", "eraser"), ("F", "fill"), ("i", "picker"), ("v", "move"), ("p", "pencil")):
        page.keyboard.press(key)
        expect(active).to_have_attribute("data-tool", tool)
    page.keyboard.press("ArrowRight")
    page.keyboard.press("Shift+ArrowDown")
    expect(editor.field("layer", "x")).to_have_value("1")
    expect(editor.field("layer", "y")).to_have_value("8")
    page.keyboard.press("Control+z")
    expect(editor.field("layer", "x")).to_have_value("0")
    page.keyboard.press("Control+y")
    expect(editor.field("layer", "y")).to_have_value("8")
    page.keyboard.press("Control+z")
    expect(editor.field("layer", "y")).to_have_value("0")  # undone, before asking to redo
    page.keyboard.press("Control+Shift+Z")
    expect(editor.field("layer", "y")).to_have_value("8")
    page.keyboard.press("Control+s")
    expect(p.locator("#save")).to_have_text("Save")
    editor.field("frame", "name").press("e")  # typing in a field is not a shortcut
    expect(active).to_have_attribute("data-tool", "pencil")
    p.locator("#play").click()
    expect(p.locator("#playInfo")).to_contain_text("Frame 1/3")
    page.keyboard.press("e")  # the player owns the keyboard
    page.keyboard.press("ArrowRight")
    expect(p.locator("#playInfo")).to_contain_text("Frame 2/3")
    expect(active).to_have_attribute("data-tool", "pencil")


def test_playlist_rename_duplicate_and_fresh_fields(editor):
    p = editor.panel
    p.locator("#plBtn").click()
    name = p.locator('#plDlg [data-pl="name"]').first
    name.fill("Morning")
    name.press("Tab")
    expect(p.locator("#plMsg")).to_contain_text('Renamed to "Morning"')
    expect(p.locator("#plsel option:checked")).to_contain_text("Morning")
    p.locator("#plNew").fill("left over")
    p.locator("#plClose").click()
    p.locator("#plBtn").click()
    expect(p.locator("#plNew")).to_have_value("")  # a dialog opens as new
    expect(p.locator("#plMsg")).to_have_text("")
    p.locator('#plDlg [data-pl="dup"]').click()
    expect(p.locator("#plsel option:checked")).to_contain_text("Morning copy")


def test_image_upload_dialog(editor, tmp_path):
    from PIL import Image

    p = editor.panel
    picture = tmp_path / "logo.png"
    Image.new("RGB", (8, 8), "red").save(picture)
    p.locator("#imagesBtn").click()
    p.locator("#imgUp").click()
    expect(p.locator("#iMsg")).to_have_text("Choose a file and a name")
    p.locator("#imgFile").set_input_files(str(picture))
    expect(p.locator("#imgName")).to_have_value("logo.png")
    p.locator("#imgUp").click()
    expect(p.locator("#iMsg")).to_have_text("Uploaded logo.png")
    expect(p.locator("#imgDlg table")).to_contain_text("logo.png")
    expect(p.locator("#imgName")).to_have_value("")  # ready for the next file


def test_gif_dialog_follows_the_options(editor, tmp_path):
    from PIL import Image

    p = editor.panel
    gif = tmp_path / "blink.gif"
    a, b = (Image.new("RGB", (64, 32), c) for c in ("red", "blue"))
    a.save(gif, save_all=True, append_images=[b], duration=100)
    p.locator("#gifBtn").click()
    expect(p.locator("#gifAdd")).to_be_disabled()
    expect(p.locator("#gifTimesBox")).to_be_hidden()
    p.locator("#gifFile").set_input_files(str(gif))
    expect(p.locator("#gifName")).to_have_value("blink")
    expect(p.locator("#gifPath")).to_have_value("gif/blink.gif")
    expect(p.locator("#gifOrig")).to_contain_text("Original: 100 ms")
    p.locator('[data-gif="fit"]').select_option("stretch")
    expect(p.locator('[data-gif="focus_x"]')).to_be_disabled()
    p.locator('[data-gif="target"]').select_option("here")
    expect(p.locator("#gifNameBox")).to_be_hidden()
    p.locator("#gifTimes").fill("3")
    expect(p.locator("#gifAdd")).to_be_enabled()
    p.locator("#gifAdd").click()
    expect(editor.frames).to_have_count(5)
    expect(p.locator("#frames .rep").last).to_contain_text("3")


def test_a_moving_layer_is_counted_previewed_and_saved(editor, tmp_path):
    p = editor.panel
    editor.field("motion", "mode").select_option("scroll")
    expect(p.locator("#animInfo")).to_contain_text("image(s)")
    expect(p.locator("#layerProps")).to_contain_text("Moves 1 px at a time, 20 images per second.")
    p.locator('[data-act="fitLoop"]').click()
    expect(editor.field("frame", "duration_s")).not_to_have_value("1")
    p.locator("#play").click()
    expect(p.locator("#playInfo")).to_contain_text("Frame 1/3")
    p.locator("#playNext").click()
    expect(p.locator("#playInfo")).to_contain_text("Frame 2/3")
    p.locator("#playClose").click()
    p.locator("#save").click()
    expect(p.locator("#save")).to_have_text("Save")
    layer = editor.saved(editor.url)["frames"][0]["layers"][0]
    assert layer["motion"] == {"mode": "scroll", "speed": 20, "direction": "left"} and layer["wrap"] is False
    assert len(ws(editor.url, "preview", source="draft")["frames"]) > 20


def test_a_gif_layer_plays(editor, tmp_path):
    from PIL import Image

    p = editor.panel
    gif = tmp_path / "blink.gif"
    a, b = (Image.new("RGB", (16, 16), c) for c in ("red", "blue"))
    a.save(gif, save_all=True, append_images=[b], duration=100, loop=0)
    req = urllib.request.Request(editor.url + "/api/led_playlist/image_upload/dev?name=blink.gif", gif.read_bytes())
    urllib.request.urlopen(req)
    p.locator("#addImage").click()
    editor.field("layer", "path").fill("blink.gif")
    expect(p.locator("#animInfo")).to_contain_text("the loop plays 5 times")
    editor.field("layer", "still").uncheck()
    expect(p.locator("#animInfo")).to_have_count(0)
