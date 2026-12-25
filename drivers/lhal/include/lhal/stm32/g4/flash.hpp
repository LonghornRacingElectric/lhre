#pragma once

#include "lhal/stm32/hal.hpp"

#if defined(STM32G4) && defined(HAL_FLASH_MODULE_ENABLED)

#include <cstddef>
#include <cstdint>

#include "lhal/flash.hpp"
#include "lhal/stm32/g4/flash_layout.hpp"

namespace lhal::stm32::g4 {

// STM32G4 on-chip flash adapter.
//
// Reads FLASH_SIZE and FLASH->OPTR.DBANK at runtime so the same class handles
// Cat. 2/4 single-bank parts (2 KB pages), Cat. 3 single-bank mode (4 KB
// pages), and Cat. 3 dual-bank mode (2 KB pages).
class Flash final : public lhal::Flash {
 public:
  Flash() = default;
  Flash(const Flash&) = delete;
  Flash& operator=(const Flash&) = delete;

  uint32_t base_address() const override;
  size_t total_size() const override;
  size_t PageSize(uint32_t address) const override;
  size_t write_size() const override;

  Status Read(uint32_t address, uint8_t* out, size_t len) const override;
  Status Erase(uint32_t address, size_t len) override;
  Status Write(uint32_t address, const uint8_t* data, size_t len) override;

  // Returns true when the device has DBANK enabled in FLASH->OPTR.
  bool is_dual_bank() const;
};

}  // namespace lhal::stm32::g4

#endif  // defined(STM32G4) && defined(HAL_FLASH_MODULE_ENABLED)
