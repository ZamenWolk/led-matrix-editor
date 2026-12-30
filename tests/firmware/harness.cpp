// Host harness for firmware/esp32/hub75/hub75_playlist.h (ESPHome and ESP-IDF are stubbed).
//
//   harness play  <frame message files...>   feed the frames, print the frames shown over time
//   harness flash <frame message files...>   same, but save to "flash" and reload first
//   harness swap  <bytes> <n> <files...>    feed n files (a playlist) and save it, limit the frame
//                                           memory to <bytes>, feed the other files, print the state
//
// Output: "ACTIVE" (or "INCOMPLETE") then "TRACE i i i ..." with the index of the frame shown at the start and
// after every frame change, with a 10 ms loop like the ESPHome interval. The first line says if
// the playlist became active.
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iterator>
#include <string>

#include "hub75_playlist.h"

static std::string slurp(const char *path) {
  std::ifstream in(path, std::ios::binary);
  return std::string(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
}

int main(int argc, char **argv) {
  if (argc < 3)
    return 2;
  if (std::string(argv[1]) == "swap") {
    using namespace hub75_playlist;
    const int old_files = std::atoi(argv[3]);
    for (int i = 4; i < 4 + old_files; i++)
      on_frame(slurp(argv[i]));
    if (!save_active())
      return 1;
    esphome::stub_ram_limit = std::strtoul(argv[2], nullptr, 10);
    int activations = 0, loading_redraws = 0;
    for (int i = 4 + old_files; i < argc; i++) {
      activations += on_frame(slurp(argv[i]));
      if (tick() && loading)
        loading_redraws++;
    }
    std::printf("version=%X frames=%zu loading=%d activations=%d loading_redraws=%d\n", (unsigned) active.version,
                active.frames.size(), loading ? 1 : 0, activations, loading_redraws);
    return 0;
  }
  const bool via_flash = std::string(argv[1]) == "flash";
  bool active_now = false;
  for (int i = 2; i < argc; i++)
    active_now = hub75_playlist::on_frame(slurp(argv[i]));
  if (!active_now) {
    std::puts("INCOMPLETE");
    return 0;
  }
  std::puts("ACTIVE");
  if (via_flash) {
    if (!hub75_playlist::save_active()) {
      std::puts("SAVE FAILED");
      return 1;
    }
    hub75_playlist::active = hub75_playlist::Playlist{};
    if (!hub75_playlist::load_saved()) {
      std::puts("LOAD FAILED");
      return 1;
    }
  }
  std::printf("TRACE %zu", hub75_playlist::current);
  size_t changes = 0;
  while (changes < 1500 && esphome::stub_now < 600000) {
    esphome::stub_now += 10;
    if (hub75_playlist::tick()) {
      std::printf(" %zu", hub75_playlist::current);
      changes++;
    }
  }
  std::puts("");
  return 0;
}
