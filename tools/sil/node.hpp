#pragma once

// HostNode exposes a board's LHAL host fakes (CAN, GPIO, ADC, TestClock) over
// a loopback TCP socket so a Python orchestrator can run multiple board
// binaries in deterministic lockstep.

#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <vector>

#include "lhal/host/adc.hpp"
#include "lhal/host/can.hpp"
#include "lhal/host/gpio.hpp"
#include "lhal/host/system.hpp"

namespace lhre::sil {

class HostNode {
 public:
  using StepFn = std::function<void(uint32_t now_ms)>;

  explicit HostNode(std::string default_name);

  lhal::host::TestClock& clock() { return clock_; }

  // All returned pointers stay valid for the lifetime of HostNode.
  lhal::host::Can* AddCan(std::string bus_name);
  lhal::host::Gpio* AddGpioInput(std::string pin_name, bool initial = false);
  lhal::host::Gpio* AddGpioOutput(std::string pin_name, bool initial = false);
  lhal::host::AdcScan* AddAdc(std::string adc_name, size_t channels,
                              uint16_t full_scale = 4095,
                              bool auto_scan = true);

  // Connects to --sil-addr=HOST:PORT (with optional --sil-name=NAME) and
  // executes lockstep commands until shutdown or EOF. Returns 0 on clean
  // shutdown, 2 on invalid CLI arguments, and 1 on transport/protocol error.
  int Run(int argc, char** argv, const StepFn& step_fn);

 private:
  struct CanEntry {
    std::string name;
    std::unique_ptr<lhal::host::Can> dev;
  };
  struct GpioInputEntry {
    std::string name;
    std::unique_ptr<lhal::host::Gpio> dev;
  };
  struct GpioOutputEntry {
    std::string name;
    std::unique_ptr<lhal::host::Gpio> dev;
    bool last_reported = false;
  };
  struct AdcEntry {
    std::string name;
    std::unique_ptr<lhal::host::AdcScan> dev;
    bool auto_scan = true;
  };

  std::string default_name_;
  lhal::host::TestClock clock_;
  std::vector<CanEntry> cans_;
  std::vector<GpioInputEntry> gpio_inputs_;
  std::vector<GpioOutputEntry> gpio_outputs_;
  std::vector<AdcEntry> adcs_;
};

}  // namespace lhre::sil
