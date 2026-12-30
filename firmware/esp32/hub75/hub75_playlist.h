#pragma once
// HUB75 playlist: frames received over MQTT are kept in RAM (PSRAM only when the
// board has it), as they were sent (raw or RLE), and cycled locally with
// millis(). A new playlist is assembled on the side and only replaces the
// current one once every frame has arrived. If both do not fit in memory, the
// current one is dropped early and `loading` is set until the new one is in; if the
// new one does not fit on its own, the saved playlist is loaded back. The active playlist is saved to a
// flash partition labelled "playlist" (see partitions.csv) and loaded at boot.
//
// Wire format (must match custom_components/led_playlist/encoding.py). Each MQTT message
// is one frame: a 20-byte big-endian header
//   0  u8   format    1
//   1  u8   encoding  0 = raw RGB565, 1 = RLE
//   2  u16  flags     repeat group, see below (0 = plain frame)
//   4  u32  version   playlist id (never 0)
//   8  u16  index     0-based position in the playlist
//   10 u16  count     number of frames
//   12 u32  ms        display time
//   16 u16  width
//   18 u16  height
// flags (repeat groups, like the repeat signs on a music sheet): a group is a run of
// consecutive frames played `repeat` times in a row, then playback goes on after it.
//   bit 0      frame starts a group
//   bit 1      frame ends a group (a one-frame group has both bits)
//   bits 2-7   reserved, 0
//   bits 8-15  repeat count (2..255) on the frame that ends the group, 0 elsewhere
// Groups do not overlap and do not nest. The whole playlist loops forever. A playlist
// whose groups are malformed is played as plain frames.
//
// then the pixels, row by row from the top-left corner:
//   raw: width*height RGB565 pixels, 2 bytes each, big-endian
//   RLE: control byte c, then
//        c = 0x00..0x7F: c+1 literal pixels (2 bytes each)
//        c = 0x80..0xFF: one pixel (2 bytes), repeated (c & 0x7F) + 2 times
//        adding up to exactly width*height pixels.

#include <cstddef>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

#include "esp_partition.h"
#include "esp_rom_crc.h"

#include "esphome/core/application.h"
#include "esphome/core/color.h"
#include "esphome/core/defines.h"
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"

namespace hub75_playlist {

static const char *const TAG = "playlist";

static constexpr int WIDTH = 128;
static constexpr int HEIGHT = 64;
static constexpr size_t PIXELS = WIDTH * HEIGHT;
static constexpr size_t RAW_BYTES = PIXELS * 2;
static constexpr size_t HEADER_BYTES = 20;
static constexpr uint8_t FORMAT = 1;
static constexpr uint8_t ENC_RAW = 0;
static constexpr uint8_t ENC_RLE = 1;
static constexpr uint16_t MAX_FRAMES = 1024;  // must match MAX_FRAMES in encoding.py
static constexpr uint32_t MIN_DURATION_MS = 40;  // must match MIN_DURATION_MS in encoding.py
static constexpr uint16_t FLAG_GROUP_START = 0x01;
static constexpr uint16_t FLAG_GROUP_END = 0x02;
static constexpr uint16_t MIN_REPEAT = 2;  // must match MIN_REPEAT in encoding.py

// Frame memory: PSRAM only when the board has it, so a big playlist cannot eat the internal
// RAM that Wi-Fi and TLS need (the default allocator falls back to it).
inline esphome::RAMAllocator<uint8_t> frame_allocator() {
#ifdef USE_PSRAM
  return {esphome::RAMAllocator<uint8_t>::ALLOC_EXTERNAL};
#else
  return {};
#endif
}

// A frame buffer, freed automatically.
class Blob {
 public:
  Blob() = default;
  explicit Blob(size_t size) : size_(size), data_(size ? frame_allocator().allocate(size) : nullptr) {
    if (!data_)
      size_ = 0;
  }
  ~Blob() { reset(); }
  Blob(Blob &&o) noexcept : size_(o.size_), data_(o.data_) {
    o.size_ = 0;
    o.data_ = nullptr;
  }
  Blob &operator=(Blob &&o) noexcept {
    if (this != &o) {
      reset();
      size_ = o.size_;
      data_ = o.data_;
      o.size_ = 0;
      o.data_ = nullptr;
    }
    return *this;
  }
  Blob(const Blob &) = delete;
  Blob &operator=(const Blob &) = delete;

  void reset() {
    if (data_)
      frame_allocator().deallocate(data_, size_);
    data_ = nullptr;
    size_ = 0;
  }
  uint8_t *data() const { return data_; }
  size_t size() const { return size_; }
  explicit operator bool() const { return data_ != nullptr; }

 private:
  size_t size_{0};
  uint8_t *data_{nullptr};
};

struct Frame {
  uint32_t duration_ms{0};
  uint16_t flags{0};  // repeat group, see the wire format
  uint8_t encoding{ENC_RAW};
  Blob data;
};

struct Playlist {
  uint32_t version{0};  // 0 = nothing loaded
  std::vector<Frame> frames;

  bool complete() const {
    if (frames.empty())
      return false;
    for (const auto &f : frames)
      if (!f.data)
        return false;
    return true;
  }
  size_t bytes() const {
    size_t total = 0;
    for (const auto &f : frames)
      total += f.data.size();
    return total;
  }
};

inline Playlist active;
inline Playlist staging;
inline size_t current = 0;
inline uint32_t shown_since = 0;
inline size_t group_start = 0;  // first frame of the group being played
inline uint16_t group_pass = 0;  // passes of that group already completed
// True = show the loading screen instead of the playlist (playback waits). Set until a playlist
// is active and while one is replaced without room to keep the old one; free to set from YAML.
inline bool loading = true;
inline bool loading_drawn = true;   // value of `loading` at the last redraw asked by tick()
inline uint32_t rejected_version = 0;  // playlist that did not fit in memory

inline bool load_saved();

// Start showing `active` from its first frame.
inline void restart_playback() {
  current = 0;
  group_start = 0;
  group_pass = 0;
  shown_since = esphome::millis();
  loading = loading_drawn = false;  // the caller redraws
}

// True when the frames' group flags are valid: groups are closed, do not nest, and repeat
// 2..255 times; a repeat count only appears on a frame that ends a group.
inline bool groups_valid(const std::vector<Frame> &frames) {
  bool open = false;
  for (const auto &f : frames) {
    const bool starts = f.flags & FLAG_GROUP_START, ends = f.flags & FLAG_GROUP_END;
    const uint16_t repeat = f.flags >> 8;
    if (starts) {
      if (open)
        return false;
      open = true;
    }
    if (ends) {
      if (!open || repeat < MIN_REPEAT)
        return false;
      open = false;
    } else if (repeat != 0) {
      return false;
    }
  }
  return !open;
}

// Malformed groups are not worth refusing the playlist for: play the frames in a straight line.
inline void drop_groups_if_invalid(Playlist &pl) {
  if (groups_valid(pl.frames))
    return;
  ESP_LOGW(TAG, "Playlist %08X has malformed repeat groups, playing it without them", (unsigned) pl.version);
  for (auto &f : pl.frames)
    f.flags = 0;
}

inline uint16_t read_be16(const uint8_t *p) { return (uint16_t(p[0]) << 8) | p[1]; }
inline uint32_t read_be32(const uint8_t *p) {
  return (uint32_t(p[0]) << 24) | (uint32_t(p[1]) << 16) | (uint32_t(p[2]) << 8) | uint32_t(p[3]);
}

// Walk a frame's pixels in order, calling emit(rgb565, count) for each run.
// Returns false if the data is malformed or doesn't cover exactly PIXELS pixels.
template<typename F> bool walk_pixels(uint8_t encoding, const uint8_t *p, size_t len, F &&emit) {
  if (encoding == ENC_RAW) {
    if (len != RAW_BYTES)
      return false;
    for (size_t i = 0; i < len; i += 2)
      emit(read_be16(p + i), 1);
    return true;
  }
  if (encoding != ENC_RLE)
    return false;
  size_t i = 0, total = 0;
  while (i < len) {
    const uint8_t c = p[i++];
    if (c & 0x80) {
      const size_t n = (c & 0x7F) + 2;
      if (i + 2 > len || total + n > PIXELS)
        return false;
      emit(read_be16(p + i), n);
      i += 2;
      total += n;
    } else {
      const size_t n = size_t(c) + 1;
      if (i + 2 * n > len || total + n > PIXELS)
        return false;
      for (size_t k = 0; k < n; k++)
        emit(read_be16(p + i + 2 * k), 1);
      i += 2 * n;
      total += n;
    }
  }
  return total == PIXELS;
}

inline bool frame_data_valid(uint8_t encoding, const uint8_t *p, size_t len) {
  return walk_pixels(encoding, p, len, [](uint16_t, size_t) {});
}

// Handle one MQTT frame message. Returns true when a complete new playlist
// has just become active (time to redraw and report the new version).
inline bool on_frame(const std::string &msg) {
  if (msg.size() < HEADER_BYTES) {
    ESP_LOGW(TAG, "Frame too short (%u bytes)", (unsigned) msg.size());
    return false;
  }
  const auto *p = reinterpret_cast<const uint8_t *>(msg.data());
  const uint8_t format = p[0];
  const uint8_t encoding = p[1];
  const uint16_t flags = read_be16(p + 2);
  const uint32_t version = read_be32(p + 4);
  const uint16_t index = read_be16(p + 8);
  const uint16_t count = read_be16(p + 10);
  const uint32_t duration = read_be32(p + 12);
  const uint16_t width = read_be16(p + 16);
  const uint16_t height = read_be16(p + 18);
  const uint8_t *data = p + HEADER_BYTES;
  const size_t len = msg.size() - HEADER_BYTES;

  if (format != FORMAT) {
    ESP_LOGW(TAG, "Unsupported frame format %u", format);
    return false;
  }
  if (width != WIDTH || height != HEIGHT) {
    ESP_LOGW(TAG, "Frame is %ux%u, panel is %dx%d", width, height, WIDTH, HEIGHT);
    return false;
  }
  if (version == 0 || count == 0 || count > MAX_FRAMES || index >= count) {
    ESP_LOGW(TAG, "Bad frame header (version %08X, frame %u/%u)", (unsigned) version, index + 1, count);
    return false;
  }
  if (!frame_data_valid(encoding, data, len)) {
    ESP_LOGW(TAG, "Frame %u/%u: invalid pixel data (encoding %u, %u bytes)", index + 1, count, encoding,
             (unsigned) len);
    return false;
  }
  if (version == active.version)
    return false;  // already showing this playlist
  if (version == rejected_version) {
    if (index != 0)
      return false;  // the rest of a playlist that did not fit
    rejected_version = 0;  // sent again: try again
  }

  if (version != staging.version || staging.frames.size() != count) {
    staging = Playlist{};  // drop any half-received older playlist
    staging.version = version;
    staging.frames.resize(count);
  }

  Blob blob(len);
  if (!blob && !active.frames.empty()) {
    ESP_LOGW(TAG, "No room for both playlists, dropping %08X", (unsigned) active.version);
    active = Playlist{};
    loading = true;
    blob = Blob(len);
  }
  if (!blob) {
    ESP_LOGE(TAG, "Playlist %08X does not fit in memory (frame %u/%u, %u bytes)", (unsigned) version, index + 1,
             count, (unsigned) len);
    staging = Playlist{};
    rejected_version = version;
    load_saved();  // bring back the previous one, if there is one
    return false;
  }
  std::memcpy(blob.data(), data, len);
  Frame &f = staging.frames[index];
  f.data = std::move(blob);
  f.encoding = encoding;
  f.flags = flags;
  f.duration_ms = duration < MIN_DURATION_MS ? MIN_DURATION_MS : duration;
  ESP_LOGD(TAG, "Frame %u/%u of playlist %08X (%u ms, %u bytes, flags %04X)", index + 1, count, (unsigned) version,
           (unsigned) f.duration_ms, (unsigned) len, (unsigned) flags);

  if (!staging.complete())
    return false;

  drop_groups_if_invalid(staging);
  active = std::move(staging);  // frees the previous playlist
  staging = Playlist{};
  restart_playback();
  ESP_LOGI(TAG, "Playlist %08X active: %u frames, %u bytes", (unsigned) active.version,
           (unsigned) active.frames.size(), (unsigned) active.bytes());
  return true;
}

// Move to the frame that follows `current`: the start of the group again while it still has passes
// left, otherwise the next frame (the first one after the last).
inline void advance() {
  const Frame &f = active.frames[current];
  if (f.flags & FLAG_GROUP_END) {
    if (++group_pass < (f.flags >> 8)) {
      current = group_start;
      return;
    }
    group_pass = 0;
  }
  size_t next = current + 1;
  if (next >= active.frames.size())
    next = 0;
  if (active.frames[next].flags & FLAG_GROUP_START) {
    group_start = next;
    group_pass = 0;
  }
  current = next;
}

// Call often (e.g. every 20 ms). Returns true when the display needs a redraw: the next frame is
// due, or `loading` changed.
inline bool tick() {
  if (loading != loading_drawn) {
    loading_drawn = loading;
    return true;
  }
  if (loading || active.frames.size() < 2)
    return false;
  const uint32_t now = esphome::millis();
  const uint32_t dur = active.frames[current].duration_ms;
  const uint32_t elapsed = now - shown_since;
  if (elapsed < dur)
    return false;
  // Keep a steady cadence; resync if we fell far behind.
  shown_since = elapsed < 2 * dur ? shown_since + dur : now;
  advance();
  return true;
}

// ------------------------------------------------------------------ flash
// Layout of the "playlist" partition:
//   0x0000  FlashHeader (one 4 KB sector)
//   0x1000  records, back to back: RecordHeader + the frame's data as received
// The header is erased first and written last, so a power cut during a save
// leaves no valid playlist (the ESP then reports 00000000 and HA resends)
// rather than a half-written one. A CRC over everything catches the rest.

static constexpr uint32_t FLASH_MAGIC = 0x51373548;  // "H75Q" (format with RLE)
static constexpr size_t FLASH_SECTOR = 4096;
static constexpr size_t FLASH_DATA_OFFSET = FLASH_SECTOR;

struct FlashHeader {
  uint32_t magic;
  uint32_t version;
  uint32_t count;
  uint32_t data_bytes;  // records, in bytes
  uint32_t crc;         // CRC32 of all records, then the fields above
};

struct RecordHeader {
  uint8_t encoding;
  uint8_t reserved;  // 0
  uint16_t flags;    // repeat group (these were reserved bytes, 0 in playlists saved before groups existed)
  uint32_t duration_ms;
  uint32_t length;
};

inline const esp_partition_t *flash_partition() {
  static const esp_partition_t *part =
      esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_ANY, "playlist");
  return part;
}

// Save the active playlist (a fraction of a second for typical RLE frames).
inline bool save_active() {
  const esp_partition_t *part = flash_partition();
  if (part == nullptr) {
    ESP_LOGW(TAG, "No 'playlist' partition: not saved (frames are lost on reboot)");
    return false;
  }
  const Playlist &pl = active;
  if (!pl.complete())
    return false;
  const size_t data_bytes = pl.frames.size() * sizeof(RecordHeader) + pl.bytes();
  if (FLASH_DATA_OFFSET + data_bytes > part->size) {
    ESP_LOGE(TAG, "Playlist needs %u bytes of flash, partition has %u", (unsigned) (FLASH_DATA_OFFSET + data_bytes),
             (unsigned) part->size);
    return false;
  }

  // 1. Invalidate the stored playlist, then clear the space for the records.
  if (esp_partition_erase_range(part, 0, FLASH_SECTOR) != ESP_OK)
    return false;
  const size_t erase_bytes = (data_bytes + FLASH_SECTOR - 1) / FLASH_SECTOR * FLASH_SECTOR;
  for (size_t off = 0; off < erase_bytes; off += FLASH_SECTOR) {
    esphome::App.feed_wdt();
    if (esp_partition_erase_range(part, FLASH_DATA_OFFSET + off, FLASH_SECTOR) != ESP_OK)
      return false;
  }

  // 2. Records.
  uint32_t crc = 0;
  size_t off = FLASH_DATA_OFFSET;
  for (const auto &f : pl.frames) {
    esphome::App.feed_wdt();
    RecordHeader rh{};
    rh.encoding = f.encoding;
    rh.flags = f.flags;
    rh.duration_ms = f.duration_ms;
    rh.length = f.data.size();
    if (esp_partition_write(part, off, &rh, sizeof(rh)) != ESP_OK ||
        esp_partition_write(part, off + sizeof(rh), f.data.data(), f.data.size()) != ESP_OK) {
      ESP_LOGE(TAG, "Flash write failed");
      return false;
    }
    crc = esp_rom_crc32_le(crc, reinterpret_cast<const uint8_t *>(&rh), sizeof(rh));
    crc = esp_rom_crc32_le(crc, f.data.data(), f.data.size());
    off += sizeof(rh) + f.data.size();
  }

  // 3. Commit.
  FlashHeader h{};
  h.magic = FLASH_MAGIC;
  h.version = pl.version;
  h.count = pl.frames.size();
  h.data_bytes = data_bytes;
  h.crc = esp_rom_crc32_le(crc, reinterpret_cast<const uint8_t *>(&h), offsetof(FlashHeader, crc));
  if (esp_partition_write(part, 0, &h, sizeof(h)) != ESP_OK)
    return false;
  ESP_LOGI(TAG, "Playlist %08X saved to flash (%u bytes)", (unsigned) pl.version, (unsigned) data_bytes);
  return true;
}

// Load the saved playlist into `active`. Call once at boot.
inline bool load_saved() {
  const esp_partition_t *part = flash_partition();
  if (part == nullptr)
    return false;
  FlashHeader h{};
  if (esp_partition_read(part, 0, &h, sizeof(h)) != ESP_OK)
    return false;
  if (h.magic != FLASH_MAGIC || h.version == 0 || h.count == 0 || h.count > MAX_FRAMES ||
      h.data_bytes > part->size - FLASH_DATA_OFFSET) {
    ESP_LOGI(TAG, "No saved playlist");
    return false;
  }

  Playlist pl;
  pl.version = h.version;
  pl.frames.resize(h.count);
  uint32_t crc = 0;
  size_t off = FLASH_DATA_OFFSET;
  const size_t end = FLASH_DATA_OFFSET + h.data_bytes;
  for (auto &f : pl.frames) {
    esphome::App.feed_wdt();
    RecordHeader rh{};
    if (off + sizeof(rh) > end || esp_partition_read(part, off, &rh, sizeof(rh)) != ESP_OK ||
        rh.length > RAW_BYTES || off + sizeof(rh) + rh.length > end) {
      ESP_LOGW(TAG, "Saved playlist is corrupt, ignoring it");
      return false;
    }
    Blob blob(rh.length);
    if (!blob) {
      ESP_LOGE(TAG, "Out of memory loading the saved playlist");
      return false;
    }
    if (esp_partition_read(part, off + sizeof(rh), blob.data(), rh.length) != ESP_OK ||
        !frame_data_valid(rh.encoding, blob.data(), rh.length)) {
      ESP_LOGW(TAG, "Saved playlist is corrupt, ignoring it");
      return false;
    }
    crc = esp_rom_crc32_le(crc, reinterpret_cast<const uint8_t *>(&rh), sizeof(rh));
    crc = esp_rom_crc32_le(crc, blob.data(), rh.length);
    f.encoding = rh.encoding;
    f.flags = rh.flags;
    f.duration_ms = rh.duration_ms < MIN_DURATION_MS ? MIN_DURATION_MS : rh.duration_ms;
    f.data = std::move(blob);
    off += sizeof(rh) + rh.length;
  }
  crc = esp_rom_crc32_le(crc, reinterpret_cast<const uint8_t *>(&h), offsetof(FlashHeader, crc));
  if (off != end || crc != h.crc) {
    ESP_LOGW(TAG, "Saved playlist is corrupt, ignoring it");
    return false;
  }

  drop_groups_if_invalid(pl);
  active = std::move(pl);
  restart_playback();
  ESP_LOGI(TAG, "Playlist %08X loaded from flash: %u frames, %u bytes", (unsigned) active.version,
           (unsigned) active.frames.size(), (unsigned) active.bytes());
  return true;
}

// ---------------------------------------------------------------- drawing

inline esphome::Color rgb565_to_color(uint16_t v) {
  const uint8_t r5 = v >> 11, g6 = (v >> 5) & 0x3F, b5 = v & 0x1F;
  return esphome::Color((r5 << 3) | (r5 >> 2), (g6 << 2) | (g6 >> 4), (b5 << 3) | (b5 >> 2));
}

// Draw the current frame. Use from the display lambda: hub75_playlist::draw(it);
template<typename D> void draw(D &it) {
  if (active.frames.empty()) {
    it.fill(esphome::Color::BLACK);
    return;
  }
  const Frame &f = active.frames[current];
  int x = 0, y = 0;
  walk_pixels(f.encoding, f.data.data(), f.data.size(), [&](uint16_t v, size_t n) {
    const esphome::Color c = rgb565_to_color(v);
    for (size_t k = 0; k < n; k++) {
      it.draw_pixel_at(x, y, c);
      if (++x == WIDTH) {
        x = 0;
        y++;
      }
    }
  });
}

}  // namespace hub75_playlist
