// Host stub: one in-memory "playlist" partition.
#pragma once
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

typedef int esp_err_t;
#define ESP_OK 0
#define ESP_FAIL -1
enum { ESP_PARTITION_TYPE_DATA = 1, ESP_PARTITION_SUBTYPE_ANY = 0xFF };
struct esp_partition_t {
  size_t size;
};

inline std::vector<uint8_t> &stub_flash() {
  static std::vector<uint8_t> mem(0x100000, 0xFF);
  return mem;
}
inline const esp_partition_t *esp_partition_find_first(int, int, const char *) {
  static const esp_partition_t part{0x100000};
  return &part;
}
inline esp_err_t esp_partition_erase_range(const esp_partition_t *, size_t off, size_t size) {
  if (off + size > stub_flash().size())
    return ESP_FAIL;
  std::memset(stub_flash().data() + off, 0xFF, size);
  return ESP_OK;
}
inline esp_err_t esp_partition_write(const esp_partition_t *, size_t off, const void *src, size_t size) {
  if (off + size > stub_flash().size())
    return ESP_FAIL;
  std::memcpy(stub_flash().data() + off, src, size);
  return ESP_OK;
}
inline esp_err_t esp_partition_read(const esp_partition_t *, size_t off, void *dst, size_t size) {
  if (off + size > stub_flash().size())
    return ESP_FAIL;
  std::memcpy(dst, stub_flash().data() + off, size);
  return ESP_OK;
}
