#pragma once

#include <cstddef>
#include <cstdint>

#include "lhal/status.hpp"

namespace lhal {

// On-chip non-volatile flash memory.
//
// Range checks never overflow 32-bit addresses. Every address and length must
// stay within [base_address(), base_address() + total_size()].
class Flash {
 public:
  virtual ~Flash() = default;

  // Physical start address of flash memory (for example 0x08000000).
  virtual uint32_t base_address() const = 0;

  // Total flash size in bytes.
  virtual size_t total_size() const = 0;

  // Erase page or sector size in bytes at `address`. Returns 0 when `address`
  // is outside [base_address(), base_address() + total_size()).
  virtual size_t PageSize(uint32_t address) const = 0;

  // Minimum program alignment and length granularity in bytes.
  virtual size_t write_size() const = 0;

  // Byte value left in memory after an erase.
  virtual uint8_t erased_byte() const { return 0xFFu; }

  // Reads `len` bytes from `address` into `out`.
  // When `len` is 0, returns kOk if `address` is in
  // [base_address(), base_address() + total_size()].
  // Returns kError when `out` is null and `len` is greater than 0.
  virtual Status Read(uint32_t address, uint8_t* out, size_t len) const = 0;

  // Erases full pages covering [address, address + len).
  // Both `address` and `address + len` must land on page boundaries within
  // bounds. When `len` is 0, returns kOk only at a valid page boundary
  // (including base_address() + total_size()).
  virtual Status Erase(uint32_t address, size_t len) = 0;

  // Programs `len` bytes from `data` to `address`.
  // Both `address - base_address()` and `len` must be multiples of
  // write_size() within bounds, and the target range must be erased.
  // Returns kError when `data` is null and `len` is greater than 0.
  // When `len` is 0, returns kOk if `address` is aligned and in bounds.
  virtual Status Write(uint32_t address, const uint8_t* data, size_t len) = 0;
};

}  // namespace lhal
