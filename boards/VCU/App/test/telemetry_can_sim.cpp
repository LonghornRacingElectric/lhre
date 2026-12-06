#include <cstdio>
#include <memory>

#include "app/vcu_app.hpp"
#include "test/bench.hpp"

namespace {

void Emit(lhal::host::Can& bus, unsigned bus_index, uint32_t time_ms) {
  for (const lhal::CanFrame& frame : bus.sent()) {
    std::printf("%u,%u,%u,", time_ms, bus_index, frame.id);
    for (unsigned i = 0; i < frame.len; ++i) {
      std::printf("%02x", frame.data[i]);
    }
    std::putchar('\n');
  }
  bus.ClearSent();
}

}  // namespace

int main() {
  static vcu::bench::Bench bench;
  const auto app = std::make_unique<vcu::App>(bench.peripherals());
  bench.Energize();
  bench.SetBrakePsi(500.0f);
  bench.SetPedalTravel(0.0f);

  for (uint32_t time_ms = 0; time_ms < 900; ++time_ms) {
    if (time_ms == 200) bench.PressRtd(true);
    if (time_ms == 250) bench.SetBrakePsi(0.0f);
    if (time_ms == 300) bench.SetPedalTravel(0.5f);
    if (time_ms == 650) bench.SetLoop(24.0f, 0.0f);
    bench.Run(*app, 1);
    Emit(bench.vcu_critical, 0, time_ms);
    Emit(bench.vcu_data, 1, time_ms);
  }
}
