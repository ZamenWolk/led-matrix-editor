# Ideas for later

Things considered and left for now, with what is already known about them. Nothing here is a commitment.
Figures are from December 2026.

## Smaller playlists: heatshrink

Frames are stored raw or run-length encoded (RLE). A third encoding would make them much smaller. Worth doing
when a playlist no longer fits the 1 MB flash partition, or when 4G data starts to matter.

Average bytes per 128x64 frame:

| Content | RLE (today) | zlib | heatshrink 9/8 |
| --- | --- | --- | --- |
| Text and icon | 1,762 | 351 | 414 |
| Photo (only 2 samples) | 6,551 | 2,587 | 3,169 |
| Smooth gradient | 192 | 223 | 252 |
| Random noise | 16,384 | 16,384 | 16,384 |

- **heatshrink is preferred over zlib:** a 512-byte window instead of about 11 KB of state plus a 16 KB buffer, and
  it can feed pixels straight to the panel. Its C library would have to be shipped with the firmware.
- **Settings:** window 9 bits, lookahead 8 bits. The lookahead (longest match) matters most; the window has to be at
  least 8 bits to reach the pixel row above. Recheck on real GIFs before fixing them.
- **Speed, estimated, not measured on the board:** heatshrink 0.5 to 5 ms per frame (up to 9 ms for noise), zlib
  (ROM decompressor) 1 to 8 ms. The shortest frame lasts 40 ms. Extrapolated from
  [laride/heatshrink](https://components.espressif.com/components/laride/heatshrink).
- **First step:** a temporary firmware log that times heatshrink, zlib and today's RLE drawing on real frames.
- **To check:** that the `heatshrink2` package installs on Home Assistant.
- Keep RLE and raw, and send whichever is smallest. Flash the ESP before Home Assistant sends the new encoding.

**Cheaper alternative:** the 8 MB flash has 960 KB unused after the `playlist` partition, so it can nearly double
(needs one flash over USB).

## Smaller playlists: store only what changed

Moving layers make this more useful: a small sprite over a photo sends the whole photo again for every step.

XOR each frame with the previous one before compressing: unchanged pixels become long runs of zeros. It works with
the existing RLE, without a new library, and combines with heatshrink. Average bytes per frame:

| Animation (sample) | RLE | RLE on changes | heatshrink | heatshrink on changes |
| --- | --- | --- | --- | --- |
| Text where only a clock changes | 1,902 | 241 | 440 | 160 |
| Sprite moving over a photo | 5,333 | 495 | 2,806 | 274 |
| Camera pan over a photo | 4,636 | 4,636 | 2,463 | 2,463 |
| One video GIF from GIPHY | 14,436 | 11,050 | 12,431 | 8,582 |

- Large gains when most of the picture stays still, small or none when everything moves. Keep it per frame: send
  the difference only when it is smaller.
- Frame 1 and the first frame of each repeat group must be complete: playback also reaches them from elsewhere.
- The ESP has to keep the decoded previous frame (16 KB) and draw from it.
- One wrong frame spoils the following ones, up to the next complete frame.

## Wire format for both

The 20-byte header stays; only the `encoding` byte takes new values.

| `encoding` | Payload |
| --- | --- |
| `0x00` | raw (today) |
| `0x01` | RLE (today) |
| `0x02` | heatshrink, window 9 bits, lookahead 8 bits |
| `0x03` and up | further encodings, one code per heatshrink setting if another is ever added |
| `0x80` + any of these | XOR with the previous frame, encoded that way |

- One code per setting: the firmware only accepts what it was built and tested for. Picking the best of 8 settings per
  frame saved just 4 to 8% on four GIFs, so start with one.
- The XOR marker is not a bit of `flags`: current firmware does not check the spare ones and would draw the XOR data.
  It does reject an unknown `encoding`.
- The playlist version does not change: it is computed from the pixels.

## Delta OTA updates

The ESP downloads only what changed in the firmware. Merged into ESPHome's dev branch
([esphome#23328](https://github.com/esphome/esphome/pull/23328)), not released yet. It saves 4G data; install time
is limited by writing flash.

- Set `allow_delta: true` and install one full update.
- The firmware publishing script (a pyscript on Home Assistant, not in this repo) would make a patch from each kept
  build to the new one, list them under `ota.delta` in `manifest.json` (`from_sha256`, `path`, `md5`), and delete
  them with their build.
- ESPHome's [patch generator](https://github.com/esphome/esphome/blob/dev/esphome/cli/delta_patch.py) imports
  ESPHome: copy it and replace its two imports. It needs `bsdiff4` and `heatshrink2`.
- That script could live in this repo, with its web folder name moved out of the code.

## Firmware

- A transfer that stops halfway, after the old playlist was dropped to make room, leaves the loading screen up.
  Reload the saved playlist after a timeout.
- The `force_update` script reinstalls even when the version is unchanged.
- If internal RAM gets short: `CONFIG_ESP_WIFI_IRAM_OPT` and `CONFIG_ESP_WIFI_RX_IRAM_OPT` set to `"n"` free up to
  about 19 KB, at the cost of Wi-Fi throughput.
- Same, for `link: both` on the modem: `wifi.disable` only stops the Wi-Fi driver. Calling `esp_wifi_deinit()` after
  it should free its memory (not tried), and `wifi.enable` must never follow.
- Cap the brightness when the board is powered by a computer's USB port, which supplies little current.
  `usb_serial_jtag_is_connected()` is true only when a USB host is talking to the board, so not on the power
  cord. Not tried in ESPHome yet. A charge-only cable to the computer would go unnoticed.

## Editor

- The Lovelace card downloads all pictures again at every refresh, which adds up with moving frames. It could keep
  them while the published version is unchanged.
- In the GIF import, rename "Borders" to "Background": it is also what transparent areas are filled with.
- The Lovelace card, the header selects and the colour swatches still build HTML strings; move them to Lit.
- If keeping the views in sync gets hard (every change has to call `render()`), turn the large parts into Lit
  components that update themselves.

## Repository

- Add a license (MIT).
- Validate the Home Assistant and HACS manifests in CI.
