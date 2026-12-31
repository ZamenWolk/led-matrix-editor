"""End-to-end test against a real Home Assistant + Mosquitto (see up.sh).

Acts like the ESP: subscribes to the frame topic and decodes every message with a port of the
firmware's parser, then checks the playlist the way the device would assemble it.

Key behaviour under test: templates are FROZEN at publish time. Nothing is re-rendered or re-sent
when an entity changes; a resend replays the frames exactly as last published (also after a restart).

    .venv-test/bin/python dev/e2e/e2e.py
"""

import asyncio
import json
import subprocess
import sys
import time
import types
from pathlib import Path

import aiohttp
import paho.mqtt.client as mqtt

ROOT = Path(__file__).parent.parent.parent
pkg = types.ModuleType("lp")
pkg.__path__ = [str(ROOT / "custom_components" / "led_playlist")]
sys.modules["lp"] = pkg
from lp import encoding, model  # noqa: E402

HA = "http://localhost:18123"
# the defaults of the integration (the real topics of the matrice-led firmware)
FRAME_TOPIC = "matrice-led/image"
STATUS_TOPIC = "matrice-led/text_sensor/playlist_version/state"
CONFIG_DIR = (Path(__file__).parent / "config").resolve()
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        failures.append(name)


class Device:
    """Minimal model of the firmware: assembles a playlist from frame messages."""

    def __init__(self) -> None:
        self.messages: list[tuple[float, dict]] = []
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.c.on_message = self._on
        self.c.connect("localhost", 11883)
        self.c.subscribe(FRAME_TOPIC, 1)
        self.c.loop_start()

    def _on(self, _c, _u, msg) -> None:
        try:
            self.messages.append((time.time(), encoding.parse_message(msg.payload)))
        except ValueError as err:
            self.messages.append((time.time(), {"error": str(err)}))

    def playlist(self, since: float = 0.0):
        """(version, frames[index]) of the newest fully received playlist since `since`, else None."""
        msgs = [m for t, m in self.messages if t >= since and "error" not in m]
        by_version: dict[int, dict[int, dict]] = {}
        order: list[int] = []
        for m in msgs:
            by_version.setdefault(m["version"], {})[m["index"]] = m
            if m["version"] not in order:
                order.append(m["version"])
        for v in reversed(order):
            frames = by_version[v]
            if len(frames) == frames[next(iter(frames))]["count"]:
                return v, [frames[i] for i in sorted(frames)]
        return None

    def publish(self, topic: str, payload: str) -> None:
        self.c.publish(topic, payload, 1)


async def wait_for(fn, timeout=20, interval=0.3):
    end = time.time() + timeout
    while time.time() < end:
        r = fn()
        if r:
            return r
        await asyncio.sleep(interval)
    return None


class Ws:
    def __init__(self, ws) -> None:
        self.ws, self.mid = ws, 0

    async def call(self, **msg):
        self.mid += 1
        await self.ws.send_json({"id": self.mid, **msg})
        while True:
            r = await self.ws.receive_json()
            if r.get("id") == self.mid:
                return r


async def open_ws(http, token) -> Ws:
    ws = await http.ws_connect(f"{HA}/api/websocket", max_msg_size=16 * 1024 * 1024)
    await ws.receive_json()
    await ws.send_json({"type": "auth", "access_token": token})
    assert (await ws.receive_json())["type"] == "auth_ok"
    return Ws(ws)


def green_pixels(raw: bytes) -> int:
    return sum(1 for i in range(0, len(raw), 2) if raw[i : i + 2] == b"\x07\xE0")


async def main() -> int:
    async with aiohttp.ClientSession() as http:
        # ---- wait for HA, onboarding -> token
        for _ in range(120):
            try:
                async with http.get(f"{HA}/api/onboarding") as r:
                    if r.status == 200:
                        break
            except aiohttp.ClientError:
                pass
            await asyncio.sleep(2)
        else:
            print("HA did not start")
            return 1
        cid = f"{HA}/"
        async with http.post(f"{HA}/api/onboarding/users", json={
            "client_id": cid, "name": "t", "username": "t", "password": "t-pass-123", "language": "en"}) as r:
            code = (await r.json())["auth_code"]
        async with http.post(f"{HA}/auth/token", data={"grant_type": "authorization_code", "code": code, "client_id": cid}) as r:
            tokens = await r.json()
        token = tokens["access_token"]
        hdr = {"Authorization": f"Bearer {token}"}

        async def flow(handler: str, steps: list[dict]) -> dict:
            async with http.post(f"{HA}/api/config/config_entries/flow", headers=hdr, json={"handler": handler, "show_advanced_options": False}) as r:
                res = await r.json()
            for data in steps:
                async with http.post(f"{HA}/api/config/config_entries/flow/{res['flow_id']}", headers=hdr, json=data) as r:
                    res = await r.json()
            return res

        async def set_state(entity: str, state: str) -> None:
            async with http.post(f"{HA}/api/states/{entity}", headers=hdr, json={"state": state}) as r:
                assert r.status in (200, 201)

        res = await flow("mqtt", [{"broker": "ledpl-mq", "port": 1883, "protocol": "3.1.1",
                                   "other_settings": {"set_client_cert": False, "set_ca_cert": "off", "transport": "tcp"}}])
        check("MQTT config entry created", res.get("type") == "create_entry", str(res))
        await asyncio.sleep(3)

        bad = await flow("led_playlist", [{"name": "x", "width": 128, "height": 64, "frame_topic": "a/+/b"}])
        check("config flow rejects wildcard publish topic", bad.get("errors", {}).get("frame_topic") == "invalid_publish_topic", str(bad))
        async with http.delete(f"{HA}/api/config/config_entries/flow/{bad['flow_id']}", headers=hdr):
            pass

        dev = Device()
        # only name + size: topics and the rest come from the defaults
        res = await flow("led_playlist", [{"name": "Hall", "width": 128, "height": 64}])
        check("config entry created with default options", res.get("type") == "create_entry", str(res))
        entry_id = res["result"]["entry_id"]

        # nothing may be sent on its own
        await asyncio.sleep(9)
        check("nothing is published at startup", not dev.messages, f"{len(dev.messages)} messages")

        w = await open_ws(http, token)
        r = await w.call(type="led_playlist/list")
        check("ws list returns the display", r["success"] and r["result"][0]["entry_id"] == entry_id, str(r))
        r = await w.call(type="get_panels")
        check("sidebar panel registered", "led-playlist" in r["result"])
        url = r["result"]["led-playlist"]["config"]["_panel_custom"]["module_url"]
        async with http.get(f"{HA}{url}") as sr:
            check("frontend JS is served from a versioned folder", sr.status == 200 and "panel.js" in await sr.text(), url)
        async with http.get(f"{HA}{url.rsplit('/', 1)[0]}/dialogs/gif.js") as sr:
            check("the frontend modules are served next to it", sr.status == 200 and "openGif" in await sr.text())
        r = await w.call(type="led_playlist/get", entry_id=entry_id)
        playlist = r["result"]["playlist"]
        st = r["result"]["status"]
        check("default topics are the real matrice-led ones", st["status_topic"] == STATUS_TOPIC and st["frame_topic"] == FRAME_TOPIC, str(st))
        r = await w.call(type="led_playlist/preview", entry_id=entry_id)
        check("card preview: nothing published yet", r["success"] and r["result"]["frames"] == [] and r["result"]["source"] == "published")

        # ---- templates, fallback
        await set_state("sensor.e2e_temp", "21.37")
        await set_state("sensor.e2e_dead", "unavailable")
        text_layer = next(l for l in playlist["frames"][0]["layers"] if l["type"] == "text")
        text_layer.update(text="{{ states('sensor.e2e_temp') | round(1) }}C", size=16, color="#00ff00", x=2, y=2)
        f2 = model.new_frame(128, 64, "Second")
        f2["duration_ms"] = 1500
        f2["background"] = "#ff0000"
        playlist["frames"].append(f2)

        r = await w.call(type="led_playlist/render_frame", entry_id=entry_id, frame=playlist["frames"][0])
        check("render_frame resolves the HA template", r["success"] and r["result"]["resolved"].get(text_layer["id"]) == "21.4C", str(r)[:300])

        dead = json.loads(json.dumps(playlist["frames"][0]))
        dl = next(l for l in dead["layers"] if l["type"] == "text")
        dl["text"] = "{{ states('sensor.e2e_dead') }}"
        dl["fallback"] = "n/a"
        r = await w.call(type="led_playlist/render_frame", entry_id=entry_id, frame=dead)
        check("unavailable entity -> fallback used and warned",
              r["success"] and r["result"]["resolved"][dl["id"]] == "n/a" and "unavailable" in r["result"]["errors"][dl["id"]], str(r)[:300])
        dl["text"] = "{{ states('x' }}"
        r = await w.call(type="led_playlist/render_frame", entry_id=entry_id, frame=dead)
        check("template syntax error -> fallback used and warned",
              r["success"] and r["result"]["resolved"][dl["id"]] == "n/a" and bool(r["result"]["errors"]), str(r)[:300])

        # ---- publish freezes the templates
        t0 = time.time()
        r = await w.call(type="led_playlist/publish", entry_id=entry_id, playlist=playlist)
        check("ws publish succeeds", r["success"] and r["result"]["info"]["frames"] == 2 and not r["result"]["info"]["warnings"], str(r)[:300])
        got = await wait_for(lambda: (p := dev.playlist(t0)) and len(p[1]) == 2 and p, 15)
        check("device assembles the 2-frame playlist", bool(got))
        v1 = got[0] if got else None
        frame0_v1 = b""
        if got:
            _, frames = got
            frame0_v1 = frames[0]["raw565"]
            check("durations carried per frame (3000 / 1500)", [f["duration_ms"] for f in frames] == [3000, 1500])
            check("frame 2 is solid red 565", frames[1]["raw565"] == b"\xF8\x00" * (128 * 64))
            g1 = green_pixels(frame0_v1)
            check("frame 1 contains the green text", g1 > 20, f"green px={g1}")
        check("every message passes the firmware validity check", all("error" not in m for _, m in dev.messages))

        r = await w.call(type="led_playlist/preview", entry_id=entry_id)
        pub_png = r["result"]["frames"][0]["png"] if r["success"] and r["result"]["frames"] else None
        check("card preview shows the published frames", r["success"] and len(r["result"]["frames"]) == 2 and bool(pub_png) and pub_png.startswith("data:image/png"))

        # ---- FROZEN: an entity change must not re-render or re-send anything
        n_before = len(dev.messages)
        await set_state("sensor.e2e_temp", "19.04")
        await asyncio.sleep(9)
        check("entity change does NOT send anything (templates frozen)", len(dev.messages) == n_before, f"{len(dev.messages) - n_before} new messages")
        r = await w.call(type="led_playlist/get", entry_id=entry_id)
        check("published version unchanged after entity change", v1 is not None and r["result"]["status"]["version"] == f"{v1:08X}", str(r["result"]["status"]))
        r = await w.call(type="led_playlist/preview", entry_id=entry_id)
        check("published preview still shows the frozen value", r["result"]["frames"][0]["png"] == pub_png)
        r = await w.call(type="led_playlist/preview", entry_id=entry_id, source="draft")
        check("draft preview shows the new value", r["result"]["frames"][0]["png"] != pub_png, "draft equals published")

        # ---- an explicit publish picks up the new value
        t1 = time.time()
        r = await w.call(type="led_playlist/publish", entry_id=entry_id)
        check("explicit publish re-evaluates templates and sends", r["success"] and not r["result"]["info"]["skipped"], str(r)[:200])
        got = await wait_for(lambda: (p := dev.playlist(t1)) and p, 15)
        check("new version differs from the old one", bool(got) and got[0] != v1)
        v2 = got[0] if got else None
        check("new frame 1 differs (19.0 vs 21.4)", bool(got) and got[1][0]["raw565"] != frame0_v1)

        n_before = len(dev.messages)
        r = await w.call(type="led_playlist/publish", entry_id=entry_id)
        await asyncio.sleep(1.5)
        check("publish with unchanged result is skipped", r["result"]["info"]["skipped"] and len(dev.messages) == n_before, str(r["result"]["info"]))

        t2 = time.time()
        r = await w.call(type="led_playlist/publish", entry_id=entry_id, force=True)
        got = await wait_for(lambda: (p := dev.playlist(t2)) and p, 15)
        check("force publishes again with a different version", bool(got) and got[0] != v2, f"{v2} -> {got and got[0]}")

        # ---- service + persistent notification on warnings
        playlist = (await w.call(type="led_playlist/get", entry_id=entry_id))["result"]["playlist"]
        tl = next(l for l in playlist["frames"][0]["layers"] if l["type"] == "text")
        tl["text"] = "{{ states('sensor.e2e_dead') }}"
        await w.call(type="led_playlist/save", entry_id=entry_id, playlist=playlist)
        t3 = time.time()
        async with http.post(f"{HA}/api/services/led_playlist/publish", headers=hdr, json={}) as sr:
            check("service led_playlist.publish accepted", sr.status == 200, str(sr.status))
        check("service publishes (fallback frozen)", bool(await wait_for(lambda: dev.playlist(t3), 15)))
        await asyncio.sleep(1)
        notes = (await w.call(type="persistent_notification/get"))["result"]
        nid = f"led_playlist_{entry_id}"
        check("headless publish with warnings raises a persistent notification", any(n["notification_id"] == nid for n in notes), str(notes)[:300])
        tl["text"] = "{{ states('sensor.e2e_temp') }}C"
        await w.call(type="led_playlist/save", entry_id=entry_id, playlist=playlist)
        async with http.post(f"{HA}/api/services/led_playlist/publish", headers=hdr, json={}) as sr:
            pass
        await asyncio.sleep(2)
        notes = (await w.call(type="persistent_notification/get"))["result"]
        check("notification dismissed once warnings are gone", not any(n["notification_id"] == nid for n in notes))

        # ---- image layers: weather icons, templated path, recolor, frozen at publish
        r = await w.call(type="led_playlist/install_weather_icons", entry_id=entry_id)
        check("starter weather icons installed", r["success"] and r["result"]["installed"] == 16 and r["result"]["updated"] == 0, str(r)[:200])
        r = await w.call(type="led_playlist/images", entry_id=entry_id)
        check("images listed (16, 16x16)", r["success"] and len(r["result"]["images"]) == 16 and all(i["w"] == 16 for i in r["result"]["images"]))
        r = await w.call(type="led_playlist/image_palette", entry_id=entry_id, path="weather/rainy.png")
        check("palette of rainy = cloud + rain", r["success"] and set(r["result"]["palette"]) == {"#b4bec8", "#2878ff"}, str(r)[:200])
        up = f"{HA}/api/led_playlist/image_upload/{entry_id}"
        async with http.post(up, params={"name": "../evil.png"}, data=b"hi", headers=hdr) as r:
            check("upload with path traversal is rejected", r.status == 400, str(r.status))
        async with http.post(up, params={"name": "x.png"}, data=b"hi", headers=hdr) as r:
            check("upload of a non-image is rejected", r.status == 400, str(r.status))
        async with http.post(up, params={"name": "x.png"}, data=b"hi") as r:
            check("upload without a login is refused", r.status == 401, str(r.status))
        async with http.post(up, params={"name": "big.png"}, data=b"\0" * 16_000_000, headers=hdr) as r:
            check("upload over 15 MB is rejected", r.status == 400 and "too large" in (await r.text()), str(r.status))
        # a phone-style photo: 4032x3024, ~9 MB, stored sideways with an EXIF rotation flag
        import io

        from PIL import Image as PILImage
        photo = PILImage.effect_noise((4032, 3024), 60).convert("RGB")
        exif = PILImage.Exif()
        exif[0x0112] = 6
        buf = io.BytesIO()
        photo.save(buf, "JPEG", quality=92, exif=exif)
        async with http.post(up, params={"name": "phone/IMG_1.jpg"}, data=buf.getvalue(), headers=hdr) as r:
            body = await r.json()
            check("a 9 MB phone photo uploads over HTTP", r.status == 200 and len(buf.getvalue()) > 5_000_000, f"{r.status} {len(buf.getvalue())}")
        check("the photo is listed upright (3024x4032)", {"id": "phone/IMG_1.jpg", "w": 3024, "h": 4032} in body["images"], str(body)[:200])
        r = await w.call(type="led_playlist/images", entry_id=entry_id)
        check("images listed after the upload (16 icons + the photo)", r["success"] and len(r["result"]["images"]) == 17)
        # an animated GIF, converted to frames by HA
        from io import BytesIO

        from PIL import Image as GifImage
        shots = [GifImage.new("RGB", (32, 32), c) for c in ((255, 0, 0), (0, 0, 255))]
        buf = BytesIO()
        shots[0].save(buf, "GIF", save_all=True, append_images=shots[1:], duration=[60, 70])
        async with http.post(up, params={"name": "gif/two.gif"}, data=buf.getvalue(), headers=hdr) as r:
            check("GIF upload", r.status == 200, str(r.status))
        r = await w.call(type="led_playlist/import_animation", entry_id=entry_id, path="gif/two.gif", options={"fit": "stretch"})
        check("GIF becomes frames with their timings", r["success"] and [f["duration_ms"] for f in r["result"]["frames"]] == [60, 70], str(r)[:300])
        r = await w.call(type="led_playlist/import_animation", entry_id=entry_id, path="../secrets.gif")
        check("GIF import outside the images folder is refused", not r["success"] and r["error"]["code"] == "invalid", str(r)[:300])

        await set_state("weather.e2e", "sunny")
        playlist = (await w.call(type="led_playlist/get", entry_id=entry_id))["result"]["playlist"]
        img = model.new_image_layer("weather/{{ states('weather.e2e') }}.png")
        img["fallback"] = "weather/unknown.png"
        img["recolor"] = {"#ffc800": "#0000ff", "#b4bec8": "#00ffff"}  # sun -> blue, cloud -> cyan
        playlist["frames"][1]["layers"].append(img)
        r = await w.call(type="led_playlist/render_frame", entry_id=entry_id, frame=playlist["frames"][1])
        check("image template resolves to weather/sunny.png", r["success"] and r["result"]["resolved"].get(img["id"]) == "weather/sunny.png", str(r)[:300])
        sized = json.loads(json.dumps(playlist["frames"][1]))
        sl = next(l for l in sized["layers"] if l["id"] == img["id"])
        sl.update(fit="width", w=32, resize="smooth", scale=2.5)
        r = await w.call(type="led_playlist/render_frame", entry_id=entry_id, frame=sized)
        check("image fit=width 32 px, smooth: drawn 32x32", r["success"] and r["result"]["boxes"].get(img["id"], [0, 0, 0, 0])[2:] == [32, 32], str(r)[:300])
        # the uploaded phone photo, fitted to the display height: upright (3:4 portrait) and quick to draw
        ph = model.new_image_layer("phone/IMG_1.jpg")
        ph.update(fit="height", h=64, resize="smooth")
        photo_frame = json.loads(json.dumps(playlist["frames"][1]))
        photo_frame["layers"] = [ph]
        t_photo = time.time()
        r = await w.call(type="led_playlist/render_frame", entry_id=entry_id, frame=photo_frame)
        check("phone photo draws 48x64 (portrait, EXIF turned)", r["success"] and r["result"]["boxes"].get(ph["id"]) == [0, 0, 48, 64], str(r)[:300])
        check("phone photo renders in under 5 s", time.time() - t_photo < 5, f"{time.time() - t_photo:.1f}s")
        sl.update(fit="scale", scale=1.5, resize="crisp")
        r = await w.call(type="led_playlist/render_frame", entry_id=entry_id, frame=sized)
        check("image fractional scale 1.5: drawn 24x24", r["success"] and r["result"]["boxes"].get(img["id"], [0, 0, 0, 0])[2:] == [24, 24], str(r)[:300])
        t6 = time.time()
        r = await w.call(type="led_playlist/publish", entry_id=entry_id, playlist=playlist)
        check("publish with image layer ok, no warnings", r["success"] and not r["result"]["info"]["warnings"], str(r)[:300])
        got = await wait_for(lambda: (p := dev.playlist(t6)) and p, 15)
        check("device got the playlist with the image", bool(got))

        def count(raw: bytes, px: bytes) -> int:
            return sum(1 for i in range(0, len(raw), 2) if raw[i : i + 2] == px)

        sunny = got[1][1]["raw565"] if got else b""
        check("sun is recoloured blue in the published frame", count(sunny, b"\x00\x1F") > 20, f"blue px={count(sunny, b'\x00\x1F')}")
        check("no original sun yellow left", count(sunny, b"\xFE\x40") == 0)

        n_before = len(dev.messages)
        await set_state("weather.e2e", "rainy")
        await asyncio.sleep(6)
        check("weather change sends nothing (frozen)", len(dev.messages) == n_before)
        t7 = time.time()
        r = await w.call(type="led_playlist/publish", entry_id=entry_id)
        got = await wait_for(lambda: (p := dev.playlist(t7)) and p, 15)
        rainy = got[1][1]["raw565"] if got else b""
        check("explicit publish picks the rainy icon: cloud cyan, no sun", bool(got) and count(rainy, b"\x07\xFF") > 20 and count(rainy, b"\x00\x1F") == 0, f"cyan={count(rainy, b'\x07\xFF')}")

        await set_state("weather.e2e", "tornado-x")
        t8 = time.time()
        r = await w.call(type="led_playlist/publish", entry_id=entry_id)
        check("unknown weather state falls back to unknown.png with a warning",
              r["success"] and any("fallback" in x for x in r["result"]["info"]["warnings"]), str(r["result"]["info"]))
        await wait_for(lambda: dev.playlist(t8), 15)
        # leave a clean state so the notification does not linger and later checks see no warnings
        await set_state("weather.e2e", "sunny")
        await w.call(type="led_playlist/publish", entry_id=entry_id)
        await asyncio.sleep(2)

        # ---- Material Design Icons (from HA's own frontend package)
        r = await w.call(type="led_playlist/get", entry_id=entry_id)
        check("Material icons are available (HA frontend package found)", r["success"] and r["result"]["icons_available"] is True, str(r["result"].get("icons_available")))
        r = await w.call(type="led_playlist/icon_search", entry_id=entry_id, query="weather sunny")
        names = [i["name"] for i in r["result"]["icons"]] if r["success"] else []
        check("icon search finds weather-sunny, with its SVG path",
              "weather-sunny" in names and all(i["path"].startswith("M") for i in r["result"]["icons"]), str(names)[:200])
        r = await w.call(type="led_playlist/icon_search", entry_id=entry_id, query="../../etc")
        check("icon search with odd input returns nothing, no error", r["success"] and r["result"]["icons"] == [])

        await set_state("weather.e2e", "sunny")
        playlist = (await w.call(type="led_playlist/get", entry_id=entry_id))["result"]["playlist"]
        ic = model.new_icon_layer("mdi:{{ 'weather-' ~ states('weather.e2e') }}")
        ic.update(size=24, x=100, y=36, color="#00ff00", antialias=False)
        playlist["frames"][1]["layers"].append(ic)
        r = await w.call(type="led_playlist/render_frame", entry_id=entry_id, frame=playlist["frames"][1])
        check("icon template resolves to mdi:weather-sunny, drawn 24x24",
              r["success"] and r["result"]["resolved"].get(ic["id"]) == "mdi:weather-sunny"
              and r["result"]["boxes"].get(ic["id"]) == [100, 36, 24, 24], str(r)[:300])
        t14 = time.time()
        r = await w.call(type="led_playlist/publish", entry_id=entry_id, playlist=playlist)
        check("publish with an icon layer, no warnings", r["success"] and not r["result"]["info"]["warnings"], str(r)[:300])
        got = await wait_for(lambda: (p := dev.playlist(t14)) and p, 15)
        check("the icon is in the published pixels (green)", bool(got) and green_pixels(got[1][1]["raw565"]) > 40, f"green={got and green_pixels(got[1][1]['raw565'])}")
        await set_state("weather.e2e", "no-such-state")
        t15 = time.time()
        r = await w.call(type="led_playlist/publish", entry_id=entry_id, force=True)
        check("unknown icon falls back (help-circle) with a warning",
              r["success"] and any("icon" in x and "fallback" in x for x in r["result"]["info"]["warnings"]), str(r["result"]["info"]["warnings"]))
        await wait_for(lambda: dev.playlist(t15), 15)
        await set_state("weather.e2e", "sunny")
        await w.call(type="led_playlist/publish", entry_id=entry_id, force=True)
        await asyncio.sleep(2)

        # ---- frames that move: expanded into pictures by the integration
        playlist = (await w.call(type="led_playlist/get", entry_id=entry_id))["result"]["playlist"]
        ticker = model.new_text_layer(128, "Temp {{ states('input_number.does_not_exist') }}")
        ticker.update(wrap=False, y=20, motion={"mode": "scroll", "speed": 25, "direction": "left"})
        moving = model.new_frame(128, 64, "Ticker")
        moving.update(duration_ms=30000, layers=[ticker])
        r = await w.call(type="led_playlist/animate_frame", entry_id=entry_id, frame=moving)
        anim = r.get("result", {})
        check("animate_frame returns the pictures of one loop, to be repeated",
              r["success"] and anim["images"] > 100 and anim["times"] > 1 and len(anim["shots"]) == anim["images"], str(r)[:300])
        r = await w.call(type="led_playlist/animate_frame", entry_id=entry_id, frame={**moving, "duration_ms": 3600000}, can_repeat=False)
        check("an animation too long for the display is refused", not r["success"] and r["error"]["code"] == "too_big", str(r)[:300])
        before = playlist["frames"]
        t16 = time.time()
        r = await w.call(type="led_playlist/publish", entry_id=entry_id, playlist={"version": 1, "frames": [moving], "groups": []}, force=True)
        check("publish of a moving frame", r["success"] and r["result"]["info"]["frames"] == anim["images"], str(r)[:300])
        got = await wait_for(lambda: (p := dev.playlist(t16)) and p, 40)
        check("device gets every picture, with a repeat group around the loop",
              bool(got) and len(got[1]) == anim["images"] and got[1][0]["flags"] == 1 and got[1][anim["body"] - 1]["flags"] >> 8 == anim["times"],
              str(got and len(got[1])))
        r = await w.call(type="led_playlist/preview", entry_id=entry_id, source="draft")
        check("draft card gets the same pictures", r["success"] and len(r["result"]["frames"]) == anim["images"], str(r)[:200])
        await w.call(type="led_playlist/publish", entry_id=entry_id, playlist={"version": 1, "frames": before, "groups": []}, force=True)
        await asyncio.sleep(2)

        # ---- multiple playlists per display
        r = await w.call(type="led_playlist/get", entry_id=entry_id)
        pls = r["result"]["playlists"]
        check("a single 'Default' playlist exists and is the one on the display",
              len(pls) == 1 and pls[0]["name"] == "Default" and pls[0]["active"], str(pls))
        default_id = pls[0]["id"]
        default_frames = len(r["result"]["playlist"]["frames"])
        r = await w.call(type="led_playlist/playlist_create", entry_id=entry_id, name="Night")
        check("create a new playlist", r["success"] and r["result"]["playlist_name"] == "Night" and len(r["result"]["playlists"]) == 2, str(r)[:300])
        night_id = r["result"]["playlist_id"]
        night = r["result"]["playlist"]
        night["frames"][0]["background"] = "#0000ff"
        night["frames"][0]["duration_ms"] = 2000
        r = await w.call(type="led_playlist/save", entry_id=entry_id, playlist_id=night_id, playlist=night)
        check("save into a specific playlist", r["success"] and r["result"]["playlist_id"] == night_id)
        r = await w.call(type="led_playlist/get", entry_id=entry_id, playlist_id=default_id)
        check("saving Night did not touch Default", len(r["result"]["playlist"]["frames"]) == default_frames)
        r = await w.call(type="led_playlist/get", entry_id=entry_id, playlist_id="nope")
        check("unknown playlist id is an error", not r["success"])

        t9 = time.time()
        async with http.post(f"{HA}/api/services/led_playlist/publish", headers=hdr, json={"playlist": "night"}) as sr:
            check("service publish by playlist name (case-insensitive)", sr.status == 200, str(sr.status))
        got = await wait_for(lambda: (p := dev.playlist(t9)) and p, 15)
        check("device got the 1-frame Night playlist (2 s, blue)",
              bool(got) and len(got[1]) == 1 and got[1][0]["duration_ms"] == 2000 and count(got[1][0]["raw565"], b"\x00\x1F") > 6000)
        r = await w.call(type="led_playlist/get", entry_id=entry_id)
        check("Night is now the active playlist (status + summaries)",
              r["result"]["status"]["playlist_name"] == "Night" and [p["name"] for p in r["result"]["playlists"] if p["active"]] == ["Night"]
              and r["result"]["playlist_id"] == night_id, str(r["result"]["status"]))
        async with http.post(f"{HA}/api/services/led_playlist/publish", headers=hdr, json={"playlist": "does-not-exist"}) as sr:
            check("service with an unknown playlist is rejected", sr.status >= 400, str(sr.status))

        r = await w.call(type="led_playlist/preview", entry_id=entry_id)
        check("card default follows the active playlist", r["success"] and r["result"]["playlist_name"] == "Night" and len(r["result"]["frames"]) == 1 and r["result"]["on_display"] is True)
        r = await w.call(type="led_playlist/preview", entry_id=entry_id, playlist_id="Default")
        check("card for a playlist that is not on the display says so",
              r["success"] and r["result"]["frames"] == [] and r["result"]["on_display"] is False and r["result"]["displayed_playlist"] == "Night", str(r)[:300])
        r = await w.call(type="led_playlist/preview", entry_id=entry_id, playlist_id="Default", source="draft")
        check("card draft of another playlist renders it", r["success"] and len(r["result"]["frames"]) == default_frames)

        r = await w.call(type="led_playlist/playlist_create", entry_id=entry_id, name="Night", copy_from=night_id)
        copy_id = r["result"]["playlist_id"]
        check("duplicate gets a unique name and the same content",
              r["success"] and r["result"]["playlist_name"] == "Night 2" and r["result"]["playlist"]["frames"][0]["background"] == "#0000ff", str(r)[:300])
        r = await w.call(type="led_playlist/playlist_rename", entry_id=entry_id, playlist_id=copy_id, name="night")
        check("rename to an existing name (any case) is made unique", r["success"] and r["result"]["playlist_name"] == "night 2", str(r)[:200])
        r = await w.call(type="led_playlist/playlist_rename", entry_id=entry_id, playlist_id=night_id, name="Night")
        check("renaming the active playlist keeps status in step", r["success"] and r["result"]["status"]["playlist_name"] == "Night")
        r = await w.call(type="led_playlist/playlist_delete", entry_id=entry_id, playlist_id=copy_id)
        check("delete a playlist", r["success"] and [p["name"] for p in r["result"]["playlists"]] == ["Default", "Night"], str(r)[:300])

        # deleting the playlist that is on the display leaves the display (and its frozen frames) alone
        r = await w.call(type="led_playlist/playlist_create", entry_id=entry_id, name="Temp")
        temp_id = r["result"]["playlist_id"]
        t10 = time.time()
        r = await w.call(type="led_playlist/publish", entry_id=entry_id, playlist_id=temp_id)
        check("publish a specific playlist from the editor path", r["success"] and r["result"]["info"]["playlist_name"] == "Temp", str(r)[:300])
        await wait_for(lambda: dev.playlist(t10), 15)
        n_before = len(dev.messages)
        r = await w.call(type="led_playlist/playlist_delete", entry_id=entry_id, playlist_id=temp_id)
        await asyncio.sleep(1.5)
        r2 = await w.call(type="led_playlist/get", entry_id=entry_id)
        check("deleting the active playlist sends nothing and keeps the published frames",
              r["success"] and len(dev.messages) == n_before and r2["result"]["status"]["frames"] == 1 and not any(p["active"] for p in r2["result"]["playlists"]), str(r2["result"]["status"]))
        r = await w.call(type="led_playlist/playlist_delete", entry_id=entry_id, playlist_id=night_id)
        r = await w.call(type="led_playlist/playlist_create", entry_id=entry_id, name="Night")
        night_id = r["result"]["playlist_id"]
        check("recreate Night for the restart test", r["success"])
        # back to Default on the display, so the following sections work on the playlist they expect
        t11 = time.time()
        async with http.post(f"{HA}/api/services/led_playlist/publish", headers=hdr, json={"playlist": "Default", "force": True}) as sr:
            pass
        await wait_for(lambda: dev.playlist(t11), 15)
        r = await w.call(type="led_playlist/get", entry_id=entry_id)
        check("Default is on the display again", r["result"]["status"]["playlist_name"] == "Default" and [p["name"] for p in r["result"]["playlists"] if p["active"]] == ["Default"])

        # ---- select entity: the playlist on the display
        async def sel_state():
            async with http.get(f"{HA}/api/states", headers=hdr) as sr:
                allst = await sr.json()
            return next((x for x in allst if x["entity_id"].startswith("select.") and x["attributes"].get("options") and "Default" in x["attributes"]["options"]), None)

        st = await sel_state()
        check("select entity exists with the playlist names as options",
              st is not None and st["attributes"]["options"] == ["Default", "Night"], str(st)[:300])
        sel_id = st["entity_id"] if st else "select.missing"
        check("select state is the playlist on the display", st is not None and st["state"] == "Default", str(st and st["state"]))
        check("select exposes version / in_sync attributes", st is not None and st["attributes"].get("version") and "in_sync" in st["attributes"])

        t12 = time.time()
        async with http.post(f"{HA}/api/services/select/select_option", headers=hdr, json={"entity_id": sel_id, "option": "Night"}) as sr:
            check("select_option accepted", sr.status == 200, str(sr.status))
        got = await wait_for(lambda: (p := dev.playlist(t12)) and p, 15)
        check("choosing a playlist publishes it to the device", bool(got) and len(got[1]) == 1)
        await asyncio.sleep(0.5)
        st = await sel_state()
        check("select state follows to Night", st is not None and st["state"] == "Night", str(st and st["state"]))
        async with http.post(f"{HA}/api/services/select/select_option", headers=hdr, json={"entity_id": sel_id, "option": "Nope"}) as sr:
            check("choosing a playlist that does not exist is rejected", sr.status >= 400, str(sr.status))

        r = await w.call(type="led_playlist/get", entry_id=entry_id)
        night_id2 = next(p["id"] for p in r["result"]["playlists"] if p["name"] == "Night")
        await w.call(type="led_playlist/playlist_rename", entry_id=entry_id, playlist_id=night_id2, name="Evening")
        await asyncio.sleep(0.5)
        st = await sel_state()
        check("renaming updates the options and the state", st is not None and st["attributes"]["options"] == ["Default", "Evening"] and st["state"] == "Evening", str(st and (st["state"], st["attributes"]["options"])))
        await w.call(type="led_playlist/playlist_rename", entry_id=entry_id, playlist_id=night_id2, name="Night")

        t13 = time.time()
        async with http.post(f"{HA}/api/services/select/select_option", headers=hdr, json={"entity_id": sel_id, "option": "Default"}) as sr:
            pass
        await wait_for(lambda: dev.playlist(t13), 15)
        await asyncio.sleep(0.5)
        st = await sel_state()
        check("back on Default", st is not None and st["state"] == "Default", str(st and st["state"]))

        # ---- out of sync -> resend of the FROZEN frames (not a re-render)
        last = (await w.call(type="led_playlist/get", entry_id=entry_id))["result"]["status"]["version"]
        await set_state("sensor.e2e_temp", "5.55")  # would change what a re-render produces
        print("... waiting 32 s for the out-of-sync guard window")
        await asyncio.sleep(32)
        before = dev.playlist(0)
        t4 = time.time()
        dev.publish(STATUS_TOPIC, "00000000")
        got = await wait_for(lambda: dev.playlist(t4), 15)
        check("display reporting 00000000 gets the playlist resent", bool(got))
        check("resend keeps the same version", bool(got) and f"{got[0]:08X}" == last, f"{got and f'{got[0]:08X}'} vs {last}")
        check("resend replays frozen frames (same pixels as last publish)", bool(got) and bool(before) and got[1][0]["raw565"] == before[1][0]["raw565"])
        r = await w.call(type="led_playlist/get", entry_id=entry_id)
        check("status exposes device_version", r["result"]["status"]["device_version"] == "00000000")
        dev.publish(STATUS_TOPIC, last)
        await asyncio.sleep(1.5)
        r = await w.call(type="led_playlist/get", entry_id=entry_id)
        check("matching version report marks display in sync", r["result"]["status"]["in_sync"] is True, str(r["result"]["status"]))

        # ---- fonts
        r = await w.call(type="led_playlist/font_google", entry_id=entry_id, family="Silkscreen", weight=400, italic=False)
        check("Google font downloaded via HA", r["success"] and any("Silkscreen" in f["family"] for f in r["result"]["fonts"]), str(r)[:300])
        r = await w.call(type="led_playlist/font_google", entry_id=entry_id, family="../../etc/passwd", weight=400, italic=False)
        check("malicious font family is rejected", not r["success"])
        await w.ws.close()

    # ---- the published frames survive a Home Assistant restart
    print("... restarting Home Assistant")
    subprocess.run(["docker", "restart", "ledpl-ha"], check=True, capture_output=True)
    async with aiohttp.ClientSession() as http:
        w = None
        for _ in range(90):
            try:
                w = await open_ws(http, token)
                r = await w.call(type="led_playlist/list")
                if r.get("success") and r["result"]:
                    break
                await w.ws.close()
            except (aiohttp.ClientError, AssertionError, KeyError):
                pass
            w = None
            await asyncio.sleep(2)
        check("HA restarted with the display loaded", w is not None)
        if w:
            r = await w.call(type="led_playlist/get", entry_id=entry_id)
            check("published version persisted across restart", r["result"]["status"]["version"] == last, str(r["result"]["status"]))
            async with http.get(f"{HA}/api/states", headers=hdr) as sr:
                allst = await sr.json()
            sel = next((x for x in allst if x["entity_id"].startswith("select.") and "Default" in x["attributes"].get("options", [])), None)
            check("select entity restored after restart (state = playlist on display)",
                  sel is not None and sel["state"] == "Default" and sel["attributes"]["options"] == ["Default", "Night"], str(sel and (sel["state"], sel["attributes"].get("options"))))
            check("playlist library persisted across restart (Default on display, Night saved)",
                  [(p["name"], p["active"]) for p in r["result"]["playlists"]] == [("Default", True), ("Night", False)]
                  and r["result"]["status"]["playlist_name"] == "Default", str(r["result"]["playlists"]))
            t5 = time.time()
            await asyncio.sleep(3)
            dev.publish(STATUS_TOPIC, "00000000")
            got = await wait_for(lambda: dev.playlist(t5), 20)
            check("after restart, a stale display still gets the same frozen playlist", bool(got) and f"{got[0]:08X}" == last, str(got and f"{got[0]:08X}"))
            r = await w.call(type="led_playlist/preview", entry_id=entry_id)
            check("card preview works from persisted frames after restart", r["success"] and len(r["result"]["frames"]) == 2)
            legacy = (await w.call(type="led_playlist/get", entry_id=entry_id, playlist_id="Default"))["result"]["playlist"]
            await w.ws.close()

    # ---- storage written by the version without playlists is migrated to one "Default" playlist
    print("... restarting Home Assistant with the old single-playlist storage")
    subprocess.run(["docker", "stop", "ledpl-ha"], check=True, capture_output=True)
    rewrite = (
        "import json,sys\n"
        f"p='/config/.storage/led_playlist.{entry_id}'\n"
        "d=json.load(open(p)); d['data']=json.loads(sys.argv[1]); json.dump(d,open(p,'w'))\n"
        f"q='/config/.storage/led_playlist.{entry_id}.published'\n"
        "d=json.load(open(q)); d['data'].pop('playlist_id',None); d['data'].pop('playlist_name',None); json.dump(d,open(q,'w'))\n"
    )
    res = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "python3", "-v", f"{CONFIG_DIR}:/config",
         "ghcr.io/home-assistant/home-assistant:stable", "-c", rewrite, json.dumps(legacy)],
        capture_output=True, text=True,
    )
    check("old-format storage written for the migration test", res.returncode == 0, res.stderr[-300:])
    subprocess.run(["docker", "start", "ledpl-ha"], check=True, capture_output=True)
    async with aiohttp.ClientSession() as http:
        w = None
        for _ in range(90):
            try:
                w = await open_ws(http, token)
                r = await w.call(type="led_playlist/list")
                if r.get("success") and r["result"]:
                    break
                await w.ws.close()
            except (aiohttp.ClientError, AssertionError, KeyError):
                pass
            w = None
            await asyncio.sleep(2)
        check("HA restarted with the old storage", w is not None)
        if w:
            r = await w.call(type="led_playlist/get", entry_id=entry_id)
            pls = r["result"]["playlists"]
            check("old storage becomes a single 'Default' playlist", len(pls) == 1 and pls[0]["name"] == "Default", str(pls))
            check("its frames are intact", len(r["result"]["playlist"]["frames"]) == len(legacy["frames"]))
            check("the previously published frames are attributed to Default (active)",
                  pls[0]["active"] and r["result"]["status"]["playlist_name"] == "Default" and r["result"]["status"]["version"] == last, str(r["result"]["status"]))
            r = await w.call(type="led_playlist/playlist_delete", entry_id=entry_id, playlist_id=pls[0]["id"])
            check("the last playlist cannot be deleted", not r["success"] and "at least one" in str(r), str(r)[:200])
            await w.ws.close()

    print(f"\n{len(failures)} failure(s)" if failures else "\nALL PASSED")
    return 1 if failures else 0


sys.exit(asyncio.run(main()))
