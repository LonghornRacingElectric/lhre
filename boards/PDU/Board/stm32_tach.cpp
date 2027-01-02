#include "stm32_tach.hpp"

#include "main.h"

namespace pdu::board {
namespace {

volatile uint32_t g_pulses[kNumTach];

void Count(TachId id) {
  // Single 32-bit store: the task's read can't tear.
  g_pulses[Index(id)] = g_pulses[Index(id)] + 1;
}

}  // namespace

uint32_t Stm32Tach::PulseCount(TachId id) { return g_pulses[Index(id)]; }

}  // namespace pdu::board

// Every EXTI line on this board is a fan tach (EXTI15_10 in
// Core/Src/stm32g4xx_it.c). Overrides the HAL's empty weak default; nothing
// else in the firmware defines it.
extern "C" void HAL_GPIO_EXTI_Callback(uint16_t pin) {
  switch (pin) {
    case RAD_FANS_TACH_Pin:
      pdu::board::Count(pdu::TachId::kRadFans);
      break;
    case BATT_FANS1_TACH_Pin:
      pdu::board::Count(pdu::TachId::kBattFans1);
      break;
    case BATT_FANS2_TACH_Pin:
      pdu::board::Count(pdu::TachId::kBattFans2);
      break;
    default:
      break;
  }
}
