# LED Playlist for Home Assistant

A WYSIWYG editor for a **128x64 HUB75 LED playlist**, published over MQTT as RGB565 to an ESP32.
It is a custom integration (backend) with a sidebar editor panel and a Lovelace card (frontend).

- **Several named playlists per display** (Day, Night, Party...): you edit any of them, and publishing one puts it
  on the display (the ESP holds one playlist at a time)
- Playlist of frames, each with its own **display time** (40 ms minimum), and **repeat groups** ("play frames 1 to 4 three times")
- Per frame: **uniform background colour** + ordered **layers**
  - **Pixel layers**: pencil, eraser, flood fill, colour picker, brush size, undo/redo
  - **Text layers**: Home Assistant **templates** (`{{ states('sensor.x') }}`, `now()`, `{% if %}`...),
    font, size, colour, alignment, wrapping, crisp or anti-aliased, and **colour tags** to colour part of the text
  - **Icon layers**: any of the ~7,400 **Material Design Icons** (`mdi:thermometer`...), one colour, any size,
    crisp or anti-aliased, with a search picker; the name can be a template
  - **Image layers**: PNG/GIF/JPEG/BMP/WebP from `<config>/led_playlist/images/` (upload in the editor or copy files),
    integer scale (nearest neighbour), **per-colour recolouring**, a **templated path**, animated files are played
- **Fonts**: download from **Google Fonts** in one click, or copy `.ttf` / `.otf` files into
  `<config>/led_playlist/fonts/` (sub-folders allowed; optional extra directory in the options)
- **Import GIF** (also animated WebP / PNG): a new playlist, or frames inserted into the open one. You choose the
  framing (crop with a movable focus, borders or stretch), the range of frames, every Nth frame, the time per frame (the original one is shown), the number
  of colours, brightness, contrast and saturation, with an animated preview and the size as sent. The frames are
  ordinary pixel frames, editable afterwards. Frames shorter than 40 ms are merged so the speed is kept
- **Motion and animated images**: any layer can scroll, slide or bounce, and an image layer plays an animated file
  (see [Motion](#motion-and-animated-images))
- **▶ Preview** in the editor plays the open playlist, unsaved edits included, with its display times and repeat groups.
  Drag the position bar to move in the loop, jump between frames (arrow keys) or step one image at a time (`,` and `.`)
- The preview is rendered **by the server and quantised to RGB565**, so what you see is what the panel gets
- **Templates are frozen when you publish.** Nothing is re-rendered or re-sent when an entity changes: what you
  published stays on the display until you publish again (button, `led_playlist.publish` service, or an automation)
- A template that fails, or renders `unavailable` / `unknown`, is replaced by the layer's **fallback** (default `--`)
  so a bad value is never frozen onto the panel; headless publishes raise a persistent notification about it

## Install

Copy `custom_components/led_playlist` into your HA `config/custom_components/` (or add this repo to HACS as a
custom repository), restart, then **Settings > Devices & services > Add integration > LED Playlist**.
The MQTT integration must be configured. An **LED Playlist** entry appears in the sidebar (admins only).

## Settings

| Option | Meaning |
|---|---|
| Frame topic | Topic the ESP subscribes to for frames (default `matrice-led/image`; all frames of a playlist go to this one topic) |
| Version report topic | Where the ESP reports the playlist version it runs: 8 hex digits, or `{"version": ...}` (default `matrice-led/text_sensor/playlist_version/state`) |
| QoS | MQTT QoS for frame messages (default 1) |
| Delay between frames | ms to wait between two frame messages, so the ESP can copy each into PSRAM (default 30) |
| Resend on mismatch | If the display reports a version other than the last published one (e.g. `00000000` after a flash wipe), replay the last published frames, at most once per 2 minutes |
| Extra font directory | Optional, must be listed in `allowlist_external_dirs` |

Resends replay the frames **exactly as last published** (stored in `.storage`, so this also works after a Home Assistant
restart); they never re-evaluate templates. Nothing is published at startup.

**Refreshing on a schedule** is an automation, e.g. every morning (the publish is skipped when the result is unchanged):

```yaml
automation:
  - alias: Refresh LED playlist
    triggers: [{ trigger: time, at: "04:00:00" }]
    actions: [{ action: led_playlist.publish }]
```

Frames are **not retained**: all frames share one topic, so a retained message could only ever hold the last one.
The firmware keeps the playlist in flash, and HA re-sends when the version report says it is out of sync.

## Wire format (matches the firmware's `hub75_playlist.h`)

One MQTT message per frame, 20-byte big-endian header, then pixels row by row from the top-left:

```
0  u8  format = 1          10 u16 count
1  u8  encoding 0 raw / 1 RLE  12 u32 display time (ms)
2  u16 flags (repeat group) 16 u16 width
4  u32 playlist version   18 u16 height
8  u16 frame index
```

`flags` carries the repeat group (0 = plain frame): bit 0 = frame starts a group, bit 1 = frame ends it (a one-frame
group has both), bits 8-15 = repeat count (2..255) on the frame that ends the group. A firmware that does not know
groups ignores the field and plays the frames in a straight line.

Pixels are big-endian RGB565 (raw), or PackBits over 16-bit pixels (RLE); whichever is smaller is sent.
The playlist version is a CRC of the content (never 0), so an unchanged playlist is never re-sent, and an
identical resend is ignored by the display. `led_playlist.publish` with `force: true` salts the version.

## ESP32 firmware

The matching ESPHome firmware (HUB75 panel on an ESP32-S3, frames received over MQTT, playlist saved to flash) is in
[`firmware/esp32/`](firmware/esp32/README.md): `hub75_playlist.h` plus an example YAML with placeholders for the
broker, OTA host and secrets.

## Lovelace card

Loaded automatically on every dashboard (no resource to add).

```yaml
type: custom:led-playlist-card
title: Hall display        # optional
entry_id: 01ABC...         # optional, defaults to the first display
source: published          # published = what the display shows (frozen), draft = saved playlist, templates as of now
playlist: Night           # optional: a playlist name; default = the one on the display
led: true                  # round LEDs (false = flat pixels)
refresh: 30                # seconds between reloads
show_publish: false        # admin-only Publish button
```

With `source: published` and a `playlist` that is not the one on the display, the card says so instead of
showing something else. With `source: draft` it shows that playlist's saved frames.

## Service

`led_playlist.publish` (`entry_id`, `playlist`, `force`, all optional): evaluate the templates now, render and send.
`playlist` is the name (or id) of a saved playlist, case-insensitive; without it the playlist already on the display
is republished. Displays that have no playlist of that name are skipped, and it is an error if none has it.
Skipped when the result is identical to what is already published; `force: true` sends anyway with a fresh version.

```yaml
# e.g. switch the display to the night playlist at sunset
automation:
  - trigger: { platform: sun, event: sunset }
    action:
      - action: select.select_option
        target: { entity_id: select.hall_display_playlist }
        data: { option: Night }
      # or, equivalent: led_playlist.publish with data: { playlist: Night }
```

## Playlists

The editor header has a playlist selector and a **Playlists...** dialog to create (empty), duplicate, rename and
delete playlists (a display always keeps at least one). Switching playlists saves your edits to the one you leave.

- **On display** marks the playlist that was last published. The card and the automatic resend (when the display
  reports a different version) follow it: they replay its frozen frames, whatever you are editing.
- **Entity:** each display gets a `select` entity (named "Playlist", e.g. `select.<display>_playlist`). Its options
  are the playlist names and its state is the playlist on the display. Choosing an option publishes that playlist
  (templates evaluated at that moment, like the service), so it works in dashboards, scripts and voice assistants.
  Attributes: `version`, `published_at`, `frames`, `device_version`, `in_sync`. The state is empty until something is
  published, or after the playlist on the display was deleted.
- Deleting the playlist that is on the display does not change the display; it keeps showing it until you publish
  another one.
- Existing single-playlist setups are migrated on first start: the playlist becomes "Default" and stays on the display.

## Repeat groups

Like the repeat signs on a music sheet: a **repeat group** is a run of consecutive frames played **N times in a row**
(2 to 255, N counts the plays, so 3 means three plays in total), after which the playlist goes on. The whole playlist
still loops forever. Frames 1-4 three times, then frame 5 once, then frames 6-7 five times is two groups.

- In the frame properties, **Repeat group**: set *From*, *To* and *Times*, then **Group**. Shift-click a frame in the
  list to select a range first (it fills *From* / *To*). A grouped frame shows an orange bar, `|:` on the first frame
  and `:| x3` on the last. Select a grouped frame to change *Times* or **Ungroup**.
- Groups do not overlap and do not nest. Deleting the first or last frame of a group shrinks it, deleting all of its
  frames removes it; moving a frame out of the order a group needs drops that group.
- The loop time shown under the frame list counts the repeats. The card follows the same play order.
- Frames of a group are all sent and stored once. The repeats are played by the display, so a group does not make
  the playlist bigger. The playlist id changes when a group changes, so editing a group is re-sent.

## Motion and animated images

A frame normally shows one picture for its display time. With a moving layer or an animated image it becomes a
series of pictures over that time. It stays one frame in the editor, and the firmware needs nothing new.

- **Motion** (at the bottom of a layer's properties), at a **speed** in pixels per second:
  - **Scroll**: enters on one side, leaves on the other, and starts again. A text layer is set to a single line, so
    a long text works as a ticker.
  - **Slide**: from the layer's X / Y to a target, then stays.
  - **Bounce**: inside a box, dashed on the preview. A layer larger than the box pans back and forth.
- **Animated image**: an image layer with an animated GIF / WebP / PNG plays it, over and over, with the file's own
  timings. Untick *Play the file if it is animated* to show its first picture only.
- **Display time wins**: the animation is cut off when it ends. **Time = 1 loop** sets the frame to exactly one loop.
- **Smoothness against size**: up to 25 images per second (each is shown 40 ms at least). A faster movement goes
  several pixels per image and keeps its speed. **Max images per second** of the frame lowers the number of images;
  the editor shows how many there are and how big.
- **Loops are sent once**: when a loop fits twice or more in the display time, it is sent as a repeat group. Not for
  a frame that is already in a repeat group (groups do not nest): there every loop is sent.
- The whole playlist can hold 1024 images; more is an error. A playlist over about 1 MB plays but does not fit the
  display's flash, so it is lost on reboot (publishing warns).
- The editor's own preview shows a moving layer where its X / Y put it; **▶ Preview** shows the movement.
  Templates are frozen at publish as always: a scrolling text shows the values of that moment.

To edit the pixels of a GIF instead, use **Import GIF**.

## Text layers: colour tags

Colour part of a text with tags: `Temp [c=#00ff00]21.4[/c] C`. The colour is `#rrggbb` or `#rgb`; outside any tag the
text has the layer's colour. Tags can nest (the inner colour wins, then the outer one comes back), an unclosed tag runs
to the end, and a stray `[/c]` is ignored. In the editor, select some text and press **Colour selection**.

- The tags are plain text inside the template, so the colour can be dynamic. It is resolved when you publish, like the
  rest: `[c={{ '#ff0000' if is_state('binary_sensor.door','on') else '#00ff00' }}]{{ states('sensor.x') }}[/c]`.
- A tag whose colour is not valid (`[c=red]`) is shown as normal text. To show a valid tag as text, double the first
  bracket: `[[c=#f00]` prints `[c=#f00]`.
- Tags take no room: wrapping, alignment and the box size are computed on the text without them, and a colour that
  is still open at a line break carries on to the next line.
- A fallback text can contain tags too.
- Text is now measured the way it is drawn: crisp text uses the hinted glyph widths. Earlier versions measured crisp text
  with the anti-aliased widths, which made centred or right-aligned crisp text a few pixels off and wrapped it too
  early or too late on some fonts.

## Icon layers (Material Design Icons)

An icon layer draws a Material Design Icon in one colour. Nothing is downloaded: Home Assistant already ships the
whole set with its frontend (`hass_frontend/static/mdi`), and the integration draws the icon's SVG path itself, so
there is no extra dependency. Use **+ Icon**, then type a name (`mdi:weather-sunny`) or search by name or keyword
(`thermometer`, `wifi`, `battery`) and click a result.

- **Size** is 6 to 256 px (the icon fills a square box); **Anti-aliased** blends the rim with the background (best
  for thin strokes), unticked gives hard-edged pixels.
- The name can be a **template**, frozen at publish like text: `mdi:{{ 'weather-' ~ states('weather.home') }}`, or
  an entity's own icon: `{{ state_attr('sensor.kitchen_temp', 'icon') }}` (only icons set as an attribute; icons that
  the dashboard derives from a device class are not available to templates).
- An unknown name uses the **fallback icon** (default `mdi:help-circle-outline`) and warns, like a failing text template.
- Icons are one colour. For a multi-colour picture (a weather icon with a yellow sun and a blue cloud) use an image layer.
- Icons are 24x24 vector art. Below 16 px thin strokes get hard to read on an LED panel; the filled variants
  (not the `-outline` ones) are the clearest at small sizes.
- If your Home Assistant build does not contain the icon files, the layer says "Material icons are not available" and
  the rest keeps working.

## Image layers and weather icons

An image layer draws a small image at X/Y. Scaling is nearest-neighbour (crisp pixels), and half-transparent
pixels are snapped to opaque or empty because an LED panel has no half-lit pixels.

**Size.** *Fit* picks how the image is sized: a **scale factor** (decimals allowed, 0.05 to 16), a **width** or a
**height** in pixels (the other side follows the aspect ratio), or an **exact** width and height (may stretch).
*Resize* is **Crisp** (nearest neighbour, keeps pixel art sharp; at a non-integer size some pixels are drawn
wider than others) or **Smooth** (blends colours, best for shrinking logos and photos; no ringing, and the edges stay
hard). Sizes are limited to 1024 px per side. Recolouring happens on the original image, before resizing, so it keeps
working with both modes; Smooth adds in-between colours, so use a higher tolerance if you recolour a resized photo.

**Photos.** You can upload phone photos: up to **15 MB and 50 megapixels** (JPEG, PNG, GIF, BMP, WebP; not HEIC,
so set the phone's camera or share option to "most compatible" / JPEG). The uploaded file is kept as it is, but
when it is drawn it is shrunk to at most 1024 px on its long side, so a 12 MP photo costs the same as a small one. The
phone's rotation flag (EXIF) is honoured, so portrait photos stand upright. When you pick an image bigger than the
display in the file list, the layer is set to fit inside the display with Smooth resizing. A photo has no colour list
to recolour, but *Add source colour* still works.

**Recolouring.** The Colours section lists every colour found in the image. Change the colour next to a row and every
pixel within *Tolerance* (RGB distance, default 40) of that source colour takes the new colour; edge pixels snap to the
*nearest* source colour, so the parts of an icon stay separate. This works best on flat-colour pixel art.

**Weather.** "Images..." > "Install into weather/" copies 16 starter icons (16x16) named after Home Assistant
weather states: `sunny, clear-night, partlycloudy, cloudy, rainy, pouring, lightning, lightning-rainy, snowy,
snowy-rainy, hail, fog, windy, windy-variant, exceptional, unknown`. They are drawn in *role colours* (sun, cloud, rain,
snow, bolt, moon, wind, alert), so "Show weather roles" gives one colour picker per role. Then set the path to

    weather/{{ states('weather.home') }}.png

with fallback `weather/unknown.png`. The path is a template like text: it is evaluated and frozen when you publish.
Unknown states use the fallback and produce a warning. You can replace any icon (existing files are never
overwritten by the installer, except untouched copies of an older bundled version, which are upgraded) or add your own
with the same naming. The icons are drawn as pixel grids in `tools/make_weather_icons.py`.

Safety: paths are confined to the images folder (no `..`, absolute paths, or symlink escapes), uploads are limited to
15 MB and 50 megapixels (a signed-in admin uploads over `POST /api/led_playlist/image_upload/<entry_id>`), and an image that is missing or unreadable never blocks a publish.

## Editor tips

- Keys: `P` pencil, `E` eraser, `F` fill, `I` picker, `V` move text (arrow keys nudge, Shift = 8 px), `Ctrl+Z / Ctrl+Y`, `Ctrl+S`
- Fill acts on the active layer; tick "fill all layers" to fill what you see
- **Save** stores the playlist; **Save & publish** also sends it (Shift+click forces a new version)
- The editor preview evaluates templates with the current entity states; the card shows what is actually on the display
- Pixel fonts (Press Start 2P, Silkscreen, VT323, Pixelify Sans) at their native size with *Anti-aliased* off look best on a 64 px panel

## On a phone or tablet

Below 900 px wide the editor switches to one column. The **preview stays pinned at the top** while the tools, frames
and properties scroll underneath, so you always see what you are changing. Buttons and fields are larger, and text
fields use 16 px type so iOS does not zoom in when you tap one. The header has two rows (selects, then playlists /
undo / redo / save / publish).

- Painting with a finger on the default *Fit* preview is imprecise (each LED is about 3 px). Pick **x4** or **x6** in the
  size list to zoom; the preview then scrolls inside its box. The **Pan** tool lets one finger scroll it, any other tool
  paints or drags.
- Every number field has **−** and **+** buttons on touch screens, so a value can be tweaked without opening the
  keyboard (which also pushes the preview around). Tap for one step, hold to repeat; the longer you hold, the faster it
  goes (x5, then x20). Tapping the number itself still opens the keyboard for typing an exact value.
- The **Move text** tool drags text, image and icon layers by touch; the X / Y fields give exact positions (there are no
  arrow keys on a phone).
- A phone held sideways (under 500 px high) puts the preview and tools in a pinned left column and frames and
  properties on the right.

## Limits and notes

- Playlist size is bounded by the device: 1024 images in firmware, 256 frames in the editor, plus the flash partition. Repeats do not count
- A non-admin user can see the card preview (stored templates only) but cannot edit or publish
- Colour: truncating RGB565 packing, expanded in the preview exactly like the firmware (`(v<<3)|(v>>2)`); no gamma correction
- `.bdf` / `.pcf` bitmap fonts are not supported, TrueType pixel fonts are

Ideas for later, with what is already known about them, are in [docs/ideas.md](docs/ideas.md).

## Development

```
uv venv .venv-test --python 3.13 && uv pip install --python .venv-test -r requirements-dev.txt
.venv-test/bin/playwright install chromium          # once, for the browser tests
npm ci                                              # once, for the JavaScript linter

.venv-test/bin/python -m pytest                     # encoder, renderer, model, the firmware header on the host (needs a C++ compiler), the editor in a browser
.venv-test/bin/ruff check . && npm run lint
.venv-test/bin/complexipy custom_components dev/server.py tools --max-complexity-allowed 15
npm run test:js                                     # the playlist logic of the editor
.venv-test/bin/python dev/server.py 8765            # UI against the real renderer, no HA needed
dev/e2e/up.sh && .venv-test/bin/python dev/e2e/e2e.py   # real HA + Mosquitto in Docker, ESP simulated
dev/e2e/down.sh
```

CI runs the linters and the tests on every push; the Docker end-to-end run stays local.

Two limits are enforced: a cognitive complexity of 15 per function, and 500 lines of code per source file (blank and
comment lines not counted; tests are exempt).

The editor is plain ES modules in `custom_components/led_playlist/frontend`, with no build step. Its panels and dialogs are
[Lit](https://lit.dev) templates; Lit is committed as `vendor/lit.js`, rebuilt with `npm run vendor` after an upgrade.
State lives on the panel element, and `render()` brings the views up to date after a change.


| Module | Contents |
| --- | --- |
| `panel.js` | the editor's state, loading, saving and publishing |
| `panel/` | the panel's operations: frames, layers, undo, preview, toolbar |
| `motion.js` | what the editor knows about moving layers |
| `playlist.js` | frames, layers and repeat groups as data, without any DOM |
| `views/` | the frame list, the property panels and the GIF form |
| `canvas.js`, `keys.js`, `steppers.js` | pointer, keyboard and touch input |
| `player.js`, `dialogs/` | full preview, and the playlists, images, GIF import and fonts dialogs |
| `card.js` | the Lovelace card |
| `util.js`, `display.js` | shared helpers, and how a panel image is drawn |
