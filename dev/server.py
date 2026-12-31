"""Dev harness: serves the frontend against the real renderer/encoder, with jinja2 standing in for HA templates.

    .venv-test/bin/python dev/server.py [port]
"""

import inspect
import json
import os
import random
import sys
import time
import types
from datetime import datetime
from pathlib import Path

import aiohttp
from aiohttp import web
from jinja2.sandbox import SandboxedEnvironment

ROOT = Path(__file__).parent.parent
PKG_DIR = ROOT / "custom_components" / "led_playlist"
pkg = types.ModuleType("lp")
pkg.__path__ = [str(PKG_DIR)]
sys.modules["lp"] = pkg

from lp import animation, encoding, fonts, model, renderer, timeline  # noqa: E402
from lp import images as imglib  # noqa: E402
from lp import mdi as mdilib  # noqa: E402

W, H = 128, 64
DATA = Path(os.environ.get("LED_PLAYLIST_DEV_DATA") or ROOT / "dev" / "data")  # the UI tests use a throwaway one
DATA.mkdir(exist_ok=True)
FONTS_DIR = DATA / "fonts"
FONTS_DIR.mkdir(exist_ok=True)
STORE = DATA / "playlist.json"
registry = fonts.FontRegistry([("fonts", FONTS_DIR)])
IMAGES_DIR = DATA / "images"
IMAGES_DIR.mkdir(exist_ok=True)
images = imglib.ImageStore(IMAGES_DIR)
# Material icons: copy hass_frontend/static/mdi from a HA install to dev/data/mdi to enable them here
mdi = mdilib.MdiIcons(DATA / "mdi" if (DATA / "mdi" / "iconMetadata.json").exists() else None)

STATES = {
    "sensor.outdoor_temp": ("21.37", {"unit_of_measurement": "°C"}),
    "sensor.power": ("1234", {}),
    "light.kitchen": ("on", {}),
    "weather.home": ("sunny", {"temperature": 19}),
}
env = SandboxedEnvironment()
env.globals.update(
    states=lambda e: STATES.get(e, ("unknown", {}))[0],
    state_attr=lambda e, a: STATES.get(e, ("", {}))[1].get(a),
    is_state=lambda e, s: STATES.get(e, ("unknown", {}))[0] == s,
    now=lambda: datetime.now(),
)

library = model.normalize_library(json.loads(STORE.read_text()) if STORE.exists() else None, W, H)
active = {"id": None, "name": None}  # playlist on the (simulated) display


def assets():
    return timeline.Assets((W, H), registry, images, mdi)


def find(ref=None):
    if ref in (None, ""):
        return (model.find_playlist(library, active["id"]) if active["id"] else None) or library["playlists"][0]
    found = model.find_playlist(library, ref)
    if found is None:
        raise LookupError(f"No playlist {ref!r}")
    return found


def summaries():
    return [{"id": p["id"], "name": p["name"], "frames": len(p["playlist"]["frames"]), "active": p["id"] == active["id"]}
            for p in library["playlists"]]


def result(entry):
    return {"playlists": summaries(), "playlist_id": entry["id"], "playlist_name": entry["name"],
            "playlist": entry["playlist"], "status": status}


def persist():
    STORE.write_text(json.dumps(library))
last_messages: list[bytes] = []
status = {"version": None, "published_at": None, "frames": 0, "bytes": 0, "encodings": [], "skipped": False,
          "reason": "", "error": None, "device_version": None, "in_sync": None}


def resolve(frame):
    texts, errors = {}, {}
    for layer in frame["layers"]:
        if layer["type"] not in ("text", "image", "icon") or not layer["visible"]:
            continue
        fb = layer["fallback"]
        src = {"text": layer.get("text"), "image": layer.get("path"), "icon": layer.get("icon")}[layer["type"]]
        if not model.has_template(src):
            texts[layer["id"]] = src
            continue
        try:
            out = env.from_string(src).render()
        except Exception as err:  # noqa: BLE001
            texts[layer["id"]], errors[layer["id"]] = fb, f"template failed ({err}), used {fb!r}"
            continue
        if layer["type"] == "text" and model.is_bad_value(out):
            texts[layer["id"]], errors[layer["id"]] = fb, f"template gave {out!r}, used {fb!r}"
        else:
            texts[layer["id"]] = out
    return texts, errors


def render_frame(frame):
    frame = model.normalize_frame(frame, W, H)
    texts, errors = resolve(frame)
    res = renderer.render_for_preview(frame, texts, registry, (W, H), images, mdi)
    resolved = {k: v for k, v in texts.items() if model.has_template(next(l.get("text") or l.get("path") or l.get("icon") or "" for l in frame["layers"] if l["id"] == k))}
    resolved.update(res["used"])
    return {"png": res["png"], "boxes": res["boxes"], "errors": {**errors, **res["image_warnings"]}, "resolved": resolved}


def publish(entry, force=False):
    global last_messages
    playlist = entry["playlist"]
    frames = playlist["frames"]
    show = timeline.build(frames, [resolve(f)[0] for f in frames], model.frame_flags(playlist), assets())
    enc, flags = show.encoded, show.flags
    version = encoding.compute_version(show.shots, W, H, random.getrandbits(32) if force else 0, flags)
    last_messages = [
        encoding.build_message(encoding=e, payload=p, version=version, index=i, count=len(enc), duration_ms=ms, width=W, height=H, flags=flags[i])
        for i, (e, p, ms) in enumerate(enc)
    ]
    for m in last_messages:
        encoding.parse_message(m)  # firmware-equivalent validation
    encoding.check_flags(flags)
    status.update(version=f"{version:08X}", published_at=time.time(), frames=len(enc), bytes=sum(map(len, last_messages)),
                  encodings=[e for e, _, _ in enc], playlist_id=entry["id"], playlist_name=entry["name"])
    active.update(id=entry["id"], name=entry["name"])
    return {**result(entry), "info": {**status, "playlist_name": entry["name"]}}


def names_except(entry=None):
    return [p["name"] for p in library["playlists"] if p is not entry]


def store_playlist(entry, playlist):
    entry["playlist"] = model.normalize_playlist(playlist, W, H)
    persist()


def ws_list(_msg):
    return [{"entry_id": "dev", "title": "Dev display", "width": W, "height": H}]


def ws_get(msg):
    return {"title": "Dev display", "width": W, "height": H, **result(find(msg.get("playlist_id"))),
            "fonts": registry.list(), "fonts_dir": str(FONTS_DIR),
            "images": images.list(), "images_dir": str(IMAGES_DIR), "weather_roles": imglib.WEATHER_ROLES,
            "icons_available": mdi.available}


def ws_save(msg):
    entry = find(msg.get("playlist_id"))
    store_playlist(entry, msg["playlist"])
    return {"playlist": entry["playlist"], "playlist_id": entry["id"]}


def ws_playlist_create(msg):
    src = find(msg["copy_from"])["playlist"] if msg.get("copy_from") else model.default_playlist(W, H)
    entry = {"id": model.new_id(), "name": model.unique_name(model.clean_playlist_name(msg["name"]), names_except()),
             "playlist": model.normalize_playlist(src, W, H)}
    library["playlists"].append(entry)
    persist()
    return result(entry)


def ws_playlist_rename(msg):
    entry = find(msg["playlist_id"])
    entry["name"] = model.unique_name(model.clean_playlist_name(msg["name"], entry["name"]), names_except(entry))
    persist()
    return result(entry)


def ws_playlist_delete(msg):
    if len(library["playlists"]) < 2:
        raise ValueError("a display needs at least one playlist")
    library["playlists"].remove(find(msg["playlist_id"]))
    persist()
    return result(find())


def ws_render_frame(msg):
    return render_frame(msg["frame"])


def ws_animate_frame(msg):
    frame = model.normalize_frame(msg["frame"], W, H)
    texts, errors = resolve(frame)
    res = timeline.preview(frame, texts, assets(), msg.get("can_repeat", True), msg.get("pictures", True))
    return {**res, "errors": {**errors, **res["errors"]}}


def ws_preview(msg):
    entry = find(msg.get("playlist_id"))
    frames = entry["playlist"]["frames"]
    resolved = [resolve(f) for f in frames]
    show = timeline.build(frames, [t for t, _ in resolved], model.frame_flags(entry["playlist"]), assets())
    shown = [
        {"id": frames[i]["id"], "duration_ms": ms, "flags": word, "errors": resolved[i][1],
         "png": renderer.png_data_uri(renderer.device_view(raw, (W, H)))}
        for (raw, ms), word, i in zip(show.shots, show.flags, show.source)
    ]
    return {"width": W, "height": H, "source": msg.get("source", "published"), "playlist_id": entry["id"],
            "playlist_name": entry["name"], "on_display": entry["id"] == active["id"], "frames": shown}


def ws_publish(msg):
    entry = find(msg.get("playlist_id"))
    if "playlist" in msg:
        store_playlist(entry, msg["playlist"])
    return publish(entry, msg.get("force", False))


def ws_fonts(msg):
    return {"fonts": registry.scan() if msg.get("rescan") else registry.list(), "fonts_dir": str(FONTS_DIR)}


def ws_icon_search(msg):
    return {"available": mdi.available, "icons": mdi.search(msg.get("query", ""))}


def ws_images(_msg):
    return {"images": images.list(), "images_dir": str(IMAGES_DIR)}


def ws_image_palette(msg):
    return {"palette": images.palette(msg["path"])}


def ws_import_animation(msg):
    file = images.resolve(msg["path"])
    if file is None:
        raise ValueError(f"image {msg['path']!r} not found")
    return animation.convert(file, (W, H), msg.get("options"))


def ws_install_weather_icons(_msg):
    installed, updated = images.install_folder(PKG_DIR / "icons" / "weather", "weather")
    return {"installed": installed, "updated": updated, "images": images.list()}


async def ws_font_google(msg):
    async with aiohttp.ClientSession() as session:
        await fonts.download_google_font(session, FONTS_DIR, msg["family"], msg.get("weight", 400), msg.get("italic", False))
    return {"fonts": registry.scan()}


# the websocket commands of the integration, by name
COMMANDS = {name[3:]: fn for name, fn in list(globals().items()) if name.startswith("ws_")}


async def handle_ws(request):
    msg = await request.json()
    name = msg["type"].split("/", 1)[1]
    try:
        if name not in COMMANDS:
            raise ValueError("unknown command " + name)
        res = COMMANDS[name](msg)
        if inspect.isawaitable(res):
            res = await res
        return web.json_response({"result": res})
    except Exception as err:  # noqa: BLE001
        return web.json_response({"error": {"code": "dev_error", "message": str(err)}})


async def image_upload(request):
    """Stand-in for the HA view: the raw file in the body, the name in the query."""
    try:
        images.save_upload(request.query.get("name", ""), await request.read())
    except ValueError as err:
        return web.json_response({"message": str(err)}, status=400)
    return web.json_response({"images": images.list()})


async def last(request):
    return web.json_response([encoding.parse_message(m) | {"raw565": len(m)} for m in last_messages])


INDEX = """<!doctype html><meta charset=utf-8><title>dev</title>
<style>html,body{margin:0;height:100%;background:#fafafa;--primary-color:#03a9f4;--primary-text-color:#212121;--secondary-text-color:#727272;--divider-color:#ddd;--card-background-color:#fff;--secondary-background-color:#f0f0f0;--primary-background-color:#fafafa}</style>
<script type=module src="/static/led-playlist.js"></script>
<body><led-playlist-panel style="height:100vh"></led-playlist-panel>
<script type=module>
const send = (msg) => fetch('/ws',{method:'POST',body:JSON.stringify(msg)}).then(r=>r.json()).then(j=>j.error?Promise.reject(j.error):j.result);
const el = document.querySelector('led-playlist-panel');
await customElements.whenDefined('led-playlist-panel');
el.hass = {connection:{sendMessagePromise:send}, states:%STATES%, user:{is_admin:true}, fetchWithAuth:(u,i)=>fetch(u,i)};
</script>"""
CARD = """<!doctype html><meta charset=utf-8><title>card</title>
<style>body{margin:20px;max-width:520px;background:#fafafa;--primary-color:#03a9f4;--primary-text-color:#212121;--secondary-text-color:#727272;--divider-color:#ddd;--card-background-color:#fff;--secondary-background-color:#f0f0f0}ha-card{display:block;background:#fff;border-radius:12px;box-shadow:0 1px 4px #0003}</style>
<script type=module src="/static/led-playlist.js"></script>
<body><led-playlist-card id=c></led-playlist-card>
<script type=module>
const send = (msg) => fetch('/ws',{method:'POST',body:JSON.stringify(msg)}).then(r=>r.json()).then(j=>j.error?Promise.reject(j.error):j.result);
await customElements.whenDefined('led-playlist-card');
const c=document.getElementById('c'); c.setConfig({title:'Hall display', show_publish:true, refresh:10});
c.hass={connection:{sendMessagePromise:send}, user:{is_admin:true}};
</script>"""


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8123
    app = web.Application(client_max_size=16 * 1024 * 1024)
    app.router.add_post("/ws", handle_ws)
    app.router.add_post("/api/led_playlist/image_upload/{entry}", image_upload)
    app.router.add_get("/last", last)
    app.router.add_get("/", lambda r: web.Response(text=INDEX.replace("%STATES%", json.dumps({k: {} for k in STATES})), content_type="text/html"))
    app.router.add_get("/card", lambda r: web.Response(text=CARD, content_type="text/html"))
    app.router.add_static("/static/", PKG_DIR / "frontend", show_index=False)
    web.run_app(app, port=port, print=lambda *_: None)


if __name__ == "__main__":
    main()
