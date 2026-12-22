#include "stm32_watchdog.hpp"

#include <algorithm>

#include "main.h"

namespace pdu::board {
namespace {

// IWDG key register values (RM0440, independent watchdog chapter).
constexpr uint32_t kKeyStart = 0xCCCC;
constexpr uint32_t kKeyUnlock = 0x5555;
constexpr uint32_t kKeyReload = 0xAAAA;

// LSI / 32: one count per millisecond at the nominal 32 kHz.
constexpr uint32_t kPrescalerDiv32 = 3;
constexpr uint32_t kCountHz = LSI_VALUE / 32;

// The prescaler and reload writes cross into the LSI domain, a few LSI
// cycles each. Bounded by iterations, not HAL_GetTick(): FreeRTOS calls
// before the scheduler starts leave the HAL tick interrupt masked.
constexpr uint32_t kUpdateSpinLimit = 1000000;

}  // namespace

bool Stm32Watchdog::TakeResetFlag() {
  const bool watchdog = (RCC->CSR & RCC_CSR_IWDGRSTF) != 0;
  RCC->CSR |= RCC_CSR_RMVF;
  return watchdog;
}

void Stm32Watchdog::Start(uint32_t timeout_ms) {
  __HAL_DBGMCU_FREEZE_IWDG();
  const uint32_t counts = std::clamp<uint32_t>(
      static_cast<uint32_t>((uint64_t{timeout_ms} * kCountHz) / 1000u), 1u,
      IWDG_RLR_RL + 1u);
  IWDG->KR = kKeyStart;  // also starts the LSI
  IWDG->KR = kKeyUnlock;
  IWDG->PR = kPrescalerDiv32;
  IWDG->RLR = counts - 1u;
  for (uint32_t i = 0; i < kUpdateSpinLimit &&
                       (IWDG->SR & (IWDG_SR_PVU | IWDG_SR_RVU | IWDG_SR_WVU));
       ++i) {
  }
  IWDG->KR = kKeyReload;
}

void Stm32Watchdog::Feed(void* /*context*/) { IWDG->KR = kKeyReload; }

}  // namespace pdu::board
