#pragma once
namespace esphome {
struct Application {
  void feed_wdt() {}
};
inline Application App;
}  // namespace esphome
