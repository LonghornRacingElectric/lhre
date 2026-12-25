#pragma once

#include <cstddef>
#include <cstdint>

namespace lhal::stm32::g4 {

// STM32G4 flash programs in 64-bit double-words (8 bytes).
inline constexpr size_t kWriteSize = 8u;

// Page size for Cat. 2/4 single-bank parts and Cat. 3 dual-bank parts.
inline constexpr size_t kPageSize64Bit = 2048u;

// Page size for Cat. 3 parts configured as single-bank (DBANK = 0).
inline constexpr size_t kPageSize128Bit = 4096u;

struct EraseSpan {
  uint8_t bank;        // 1 or 2
  uint32_t first_page; // 0-based page index inside `bank`
  uint32_t page_count; // number of pages to erase
  size_t bytes;        // byte length covered by this span
};

// Overflow-safe check that [address, address + len) fits in
// [base, base + total_size].
constexpr bool InRange(uint32_t base, size_t total_size, uint32_t address,
                       size_t len) {
  if (address < base) {
    return false;
  }
  const size_t offset = static_cast<size_t>(address - base);
  return offset <= total_size && len <= total_size - offset;
}

// Returns the erase page size in bytes for the STM32G4 bank configuration.
constexpr size_t PageSizeForMode(bool has_dual_bank_option,
                                 bool dual_bank_enabled) {
  if (!has_dual_bank_option || dual_bank_enabled) {
    return kPageSize64Bit;
  }
  return kPageSize128Bit;
}

// Computes the next contiguous single-bank erase span.
// Precondition: offset + remaining <= total_size, remaining > 0, and both
// `offset` and `remaining` are multiples of the active page size.
constexpr EraseSpan NextEraseSpan(size_t offset, size_t remaining,
                                  size_t total_size, bool has_dual_bank_option,
                                  bool dual_bank_enabled) {
  if (has_dual_bank_option && dual_bank_enabled) {
    const size_t bank_size = total_size / 2u;
    const size_t page_size = kPageSize64Bit;
    if (offset < bank_size) {
      const size_t max_in_bank = bank_size - offset;
      const size_t span_bytes =
          remaining < max_in_bank ? remaining : max_in_bank;
      return EraseSpan{
          1u,
          static_cast<uint32_t>(offset / page_size),
          static_cast<uint32_t>(span_bytes / page_size),
          span_bytes,
      };
    }
    return EraseSpan{
        2u,
        static_cast<uint32_t>((offset - bank_size) / page_size),
        static_cast<uint32_t>(remaining / page_size),
        remaining,
    };
  }
  const size_t page_size = PageSizeForMode(has_dual_bank_option, false);
  return EraseSpan{
      1u,
      static_cast<uint32_t>(offset / page_size),
      static_cast<uint32_t>(remaining / page_size),
      remaining,
  };
}

}  // namespace lhal::stm32::g4
