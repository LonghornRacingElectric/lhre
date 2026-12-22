#pragma once

#include "pdu_io.hpp"

namespace pdu::board {

// AnalogInputs over the five ADCs as Core/Src/adc.c configures them: each
// scans its channels continuously into a circular DMA buffer, so a read is
// just the latest sample, with nothing to start or wait for. ADC1's scan
// also reads VREFINT, so every pin voltage is scaled by the measured VDDA
// rather than an assumed 3.3 V, and the die temperature sensor.
class Stm32Analog final : public AnalogInputs {
 public:
  // Calibrates and starts all five ADCs. Call once, after MX_ADCx_Init().
  bool Start();

  // Restarts any ADC that overran: its DMA requests stop until the overrun
  // is handled, which would otherwise freeze every reading on it silently.
  void Service() override;

  float PinVolts(AnalogId id) override;
  bool AnalogSupplyVolts(float* out) override;
  bool McuTemperatureC(float* out) override;
};

}  // namespace pdu::board
