#pragma once

#include <cstdint>

namespace pdu::board {

// The independent watchdog (IWDG), on the ~32 kHz LSI. Programmed through
// its registers rather than PDU.ioc: CubeMX would start it inside
// MX_IWDG_Init(), long before the scheduler and the control task that feeds
// it exist. Once started, only a reset stops it; NVIC_SystemReset() does, so
// the DFU path (BOOT0 + reset into the ST bootloader) isn't affected.
class Stm32Watchdog {
 public:
  // Whether the last reset came from the IWDG. Clears every reset-cause flag
  // so the next boot reads only its own; call once, first thing in main().
  static bool TakeResetFlag();

  // Starts the IWDG with about `timeout_ms` (1 ms counts, at most 4096 ms).
  // It's frozen while a debugger halts the core, so breakpoints don't reset
  // the board.
  static void Start(uint32_t timeout_ms);

  // Reloads the counter. Matches Peripherals::feed_watchdog.
  static void Feed(void* context);
};

}  // namespace pdu::board
