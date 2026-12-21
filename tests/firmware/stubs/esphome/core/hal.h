#pragma once
#include <cstdint>
namespace esphome {
inline uint32_t stub_now = 0;  // the test moves the clock
inline uint32_t millis() { return stub_now; }
}  // namespace esphome
