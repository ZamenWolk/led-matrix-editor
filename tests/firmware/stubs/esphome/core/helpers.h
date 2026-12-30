#pragma once
#include <cstddef>
#include <cstdint>
#include <cstdlib>
namespace esphome {
inline size_t stub_ram_used = 0;
inline size_t stub_ram_limit = SIZE_MAX;  // lowered by tests to run out of memory

template<typename T> struct RAMAllocator {
  enum Flags { ALLOC_EXTERNAL = 1 };
  RAMAllocator() = default;
  RAMAllocator(uint8_t) {}
  T *allocate(size_t n) {
    const size_t bytes = n * sizeof(T);
    if (stub_ram_used + bytes > stub_ram_limit)
      return nullptr;
    stub_ram_used += bytes;
    return static_cast<T *>(std::malloc(bytes));
  }
  void deallocate(T *p, size_t n) {
    stub_ram_used -= n * sizeof(T);
    std::free(p);
  }
};
}  // namespace esphome
