#pragma once
#include <cstdint>
namespace esphome {
struct Color {
  uint8_t r{0}, g{0}, b{0};
  Color() = default;
  Color(uint8_t r_, uint8_t g_, uint8_t b_) : r(r_), g(g_), b(b_) {}
  static const Color BLACK;
};
inline const Color Color::BLACK{0, 0, 0};
}  // namespace esphome
