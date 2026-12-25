#include "lhal/stm32/hal.hpp"

#if defined(STM32G4) && defined(HAL_FLASH_MODULE_ENABLED)

#include "lhal/stm32/g4/flash.hpp"

#include <cstring>

namespace lhal::stm32::g4 {
namespace {

#if defined(FLASH_OPTR_DBANK)
constexpr bool kHasDualBankOption = true;
#else
constexpr bool kHasDualBankOption = false;
#endif

// Unlocks flash for one operation and locks it again on scope exit.
class FlashLockGuard {
 public:
  FlashLockGuard() : status_(ToStatus(HAL_FLASH_Unlock())) {}
  ~FlashLockGuard() {
    if (IsOk(status_)) {
      HAL_FLASH_Lock();
    }
  }
  FlashLockGuard(const FlashLockGuard&) = delete;
  FlashLockGuard& operator=(const FlashLockGuard&) = delete;

  Status status() const { return status_; }

 private:
  Status status_;
};

}  // namespace

bool Flash::is_dual_bank() const {
#if defined(FLASH_OPTR_DBANK)
  return (FLASH->OPTR & FLASH_OPTR_DBANK) != 0U;
#else
  return false;
#endif
}

uint32_t Flash::base_address() const { return FLASH_BASE; }

size_t Flash::total_size() const { return static_cast<size_t>(FLASH_SIZE); }

size_t Flash::PageSize(uint32_t address) const {
  const uint32_t base = base_address();
  if (address < base) {
    return 0u;
  }
  if (static_cast<size_t>(address - base) >= total_size()) {
    return 0u;
  }
  return PageSizeForMode(kHasDualBankOption, is_dual_bank());
}

size_t Flash::write_size() const { return kWriteSize; }

Status Flash::Read(uint32_t address, uint8_t* out, size_t len) const {
  if (!InRange(base_address(), total_size(), address, len)) {
    return Status::kError;
  }
  if (len == 0u) {
    return Status::kOk;
  }
  if (out == nullptr) {
    return Status::kError;
  }
  std::memcpy(out, reinterpret_cast<const void*>(static_cast<uintptr_t>(address)),
              len);
  return Status::kOk;
}

Status Flash::Erase(uint32_t address, size_t len) {
  const uint32_t base = base_address();
  const size_t size = total_size();
  if (!InRange(base, size, address, len)) {
    return Status::kError;
  }
  const bool dual_bank = is_dual_bank();
  const size_t page_size = PageSizeForMode(kHasDualBankOption, dual_bank);
  const size_t start_offset = static_cast<size_t>(address - base);
  if ((start_offset % page_size) != 0u || (len % page_size) != 0u) {
    return Status::kError;
  }
  if (len == 0u) {
    return Status::kOk;
  }

  FlashLockGuard guard;
  if (!IsOk(guard.status())) {
    return guard.status();
  }
  __HAL_FLASH_CLEAR_FLAG(FLASH_FLAG_ALL_ERRORS);

  size_t offset = start_offset;
  size_t remaining = len;
  while (remaining > 0u) {
    const EraseSpan span =
        NextEraseSpan(offset, remaining, size, kHasDualBankOption, dual_bank);
    FLASH_EraseInitTypeDef erase = {};
    erase.TypeErase = FLASH_TYPEERASE_PAGES;
#if defined(FLASH_OPTR_DBANK)
    erase.Banks = span.bank == 2u ? FLASH_BANK_2 : FLASH_BANK_1;
#else
    erase.Banks = FLASH_BANK_1;
#endif
    erase.Page = span.first_page;
    erase.NbPages = span.page_count;
    uint32_t page_error = 0u;
    const HAL_StatusTypeDef s = HAL_FLASHEx_Erase(&erase, &page_error);
    if (s != HAL_OK) {
      return ToStatus(s);
    }
    offset += span.bytes;
    remaining -= span.bytes;
  }
  return Status::kOk;
}

Status Flash::Write(uint32_t address, const uint8_t* data, size_t len) {
  const uint32_t base = base_address();
  if (!InRange(base, total_size(), address, len)) {
    return Status::kError;
  }
  const size_t start_offset = static_cast<size_t>(address - base);
  if ((start_offset % kWriteSize) != 0u || (len % kWriteSize) != 0u) {
    return Status::kError;
  }
  if (len == 0u) {
    return Status::kOk;
  }
  if (data == nullptr) {
    return Status::kError;
  }

  FlashLockGuard guard;
  if (!IsOk(guard.status())) {
    return guard.status();
  }
  __HAL_FLASH_CLEAR_FLAG(FLASH_FLAG_ALL_ERRORS);

  for (size_t i = 0u; i < len; i += kWriteSize) {
    uint64_t word = 0u;
    std::memcpy(&word, data + i, kWriteSize);
    const HAL_StatusTypeDef s = HAL_FLASH_Program(
        FLASH_TYPEPROGRAM_DOUBLEWORD, address + static_cast<uint32_t>(i), word);
    if (s != HAL_OK) {
      return ToStatus(s);
    }
  }
  return Status::kOk;
}

}  // namespace lhal::stm32::g4

#endif  // defined(STM32G4) && defined(HAL_FLASH_MODULE_ENABLED)
