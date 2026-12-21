#pragma once
#include <cstddef>
#include <cstdint>
#include <cstdlib>
namespace esphome {
template<typename T> struct RAMAllocator {
  T *allocate(size_t n) { return static_cast<T *>(std::malloc(n * sizeof(T))); }
  void deallocate(T *p, size_t) { std::free(p); }
};
}  // namespace esphome
