# ESP32 firmware (ESPHome)

The display side of the integration: an ESP32-S3 driving a 128x64 HUB75 panel through ESPHome. It receives the frames
over MQTT, keeps the playlist in PSRAM, cycles it locally and saves it to flash so it survives a reboot.

| File | Purpose |
|---|---|
| `hub75/hub75_playlist.h` | C++ include: frame receiver, RLE decoder, local playback timer, flash save/load, drawing |
| `hub75/loading.png` | 128x64 loading screen used by `project-noiram.yaml` |
| `esp32.example.yaml` | ESPHome config using it (ESP32-S3, HUB75, MQTT over TLS, SIM7670 4G modem, HTTP OTA) |

The wire format is documented at the top of `hub75_playlist.h` and in the main README. It must stay in sync with
`custom_components/led_playlist/encoding.py` (`FORMAT_VERSION`, header layout, `MAX_FRAMES`, `MIN_DURATION_MS`).

## Setup

1. Copy `hub75/` into your ESPHome config folder (next to the YAML), so `hub75/hub75_playlist.h` resolves.
2. Keep `hub75/partitions.csv` (included): 8 MB flash, two 3 MB OTA app slots and a 1 MB data partition labelled
   `playlist` that holds the saved playlist. The firmware looks it up by label; without it the playlist works but is
   lost on reboot. Changing the partition table needs one flash over USB, not OTA. For another flash size, keep a
   data partition labelled `playlist` (size a multiple of 4 KB).
3. Copy `esp32.example.yaml`, rename it, and replace the placeholders (broker, OTA host, APN, pins, board preset).
4. Add the secrets to ESPHome's `secrets.yaml` (never commit that file):

   ```yaml
   led_matrix_mqtt_user: "..."
   led_matrix_mqtt_pass: "..."
   led_matrix_ota_auth: "user:password"   # basic auth for the OTA manifest URL
   ```

5. Flash it, then in the integration options make sure the topics match the YAML:
   - Frame topic = `<topic_prefix>/image` (default `matrice-led/image`)
   - Version report topic = `<topic_prefix>/text_sensor/playlist_version/state`

## How the pieces fit

- `on_message` on `<topic_prefix>/image` calls `hub75_playlist::on_frame(x)` for every frame. A new playlist is built
  on the side and only replaces the active one when every frame has arrived, then it is saved to flash.
- The `playlist_version` text sensor publishes the active playlist version as 8 hex digits (`00000000` = nothing
  loaded). The integration compares it with the last published version and resends if they differ.
- A 10 ms `interval` calls `hub75_playlist::tick()`, which advances frames using each frame's display time. Repeat
  groups (frame `flags`, see the top of `hub75_playlist.h`) are played by `advance()`: at the frame that ends a group it
  jumps back to the group's first frame until the repeat count is used up. Malformed groups are logged and ignored.
- If the old and new playlists do not fit in PSRAM together, the old one is dropped as soon as memory runs out and
  `hub75_playlist::loading` is set until the new one is complete. A new one that does not fit on its own is ignored and
  the saved one is loaded back. `draw()` does not look at `loading`: to show a loading screen, test it in the display
  lambda (see `project-noiram.yaml`).
- The flags are saved to flash with each frame (they use bytes that were reserved before), so playlists saved by older
  firmware still load, without groups.
- `tests/firmware/` builds this header on the host with stubbed ESPHome / ESP-IDF headers and checks the playback order,
  including a flash save and reload, against `encoding.play_order` (`pytest tests/test_firmware.py`).
- Frames must not be retained (all frames share one topic).
- `<topic_prefix>/update` triggers an OTA check and update over HTTP (never publish it retained).

## Notes

- The config sets `max_payload_size: 32kB`. A raw 128x64 RGB565 frame is 16 KB plus the 20-byte header, so this is
  enough; keep it at least that large.
- The example uses the `adafruit-matrix-portal-s3` pin preset. Check it against your wiring, and keep GPIO16/17
  free for the modem.
- `psram: mode: quad` is for N8-style modules, use `octal` for R8 variants (e.g. N16R8).
- The `.h` and the YAML were exported from a working setup and then anonymised: the project name, broker host,
  OTA host and APN are placeholders, and credentials are `!secret` references.
