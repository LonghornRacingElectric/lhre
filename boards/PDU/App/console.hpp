#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>

#include "lhal/uart.hpp"

namespace pdu {

// Two byte streams presented as one: the board's own USB port (CDC) and the
// ST-LINK virtual COM port on the debug header. Writes go to every connected
// stream, reads poll both. One shell and one logger then serve whichever
// cable is plugged in. Polling only: async transfers aren't supported, and
// Read() ignores its timeout (the shell polls with 0).
class TeeUart final : public lhal::Uart {
 public:
  TeeUart(lhal::Uart* first, lhal::Uart* second);

  lhal::Status Write(const uint8_t* data, size_t len,
                     uint32_t timeout_ms) override;
  lhal::Status Read(uint8_t* data, size_t len, uint32_t timeout_ms) override;
  lhal::Status WriteAsync(const uint8_t* data, size_t len,
                          lhal::CompletionCallback done,
                          void* context) override;
  lhal::Status ReadAsync(uint8_t* data, size_t len,
                         lhal::CompletionCallback done, void* context) override;
  bool connected() const override;

 private:
  lhal::Uart* streams_[2];
};

// Passes a stream through untouched while watching what's read from it for
// "update." — the command tools/dfu sends a running board before flashing
// it over USB DFU. The app polls triggered() and reboots into the ST
// bootloader.
class DfuCommandWatcher final : public lhal::Uart {
 public:
  explicit DfuCommandWatcher(lhal::Uart* stream) : stream_(stream) {}

  lhal::Status Write(const uint8_t* data, size_t len,
                     uint32_t timeout_ms) override;
  lhal::Status Read(uint8_t* data, size_t len, uint32_t timeout_ms) override;
  lhal::Status WriteAsync(const uint8_t* data, size_t len,
                          lhal::CompletionCallback done,
                          void* context) override;
  lhal::Status ReadAsync(uint8_t* data, size_t len,
                         lhal::CompletionCallback done, void* context) override;
  bool connected() const override;

  bool triggered() const { return triggered_.load(); }

 private:
  void Scan(const uint8_t* data, size_t len);

  lhal::Uart* stream_;
  size_t matched_ = 0;
  std::atomic<bool> triggered_{false};
};

}  // namespace pdu
