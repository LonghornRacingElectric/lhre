#pragma once

#include <cstdint>

#include "pdu_config.hpp"
#include "pdu_io.hpp"

// Host fakes for the pdu_io.hpp interfaces, shared by the tests and the
// sim. The LHAL host fakes (lhal/host/*) cover GPIO, PWM, CAN and UART.
namespace pdu::fakes {

class Analog final : public AnalogInputs {
 public:
  float PinVolts(AnalogId id) override { return pin_v_[Index(id)]; }

  bool AnalogSupplyVolts(float* out) override {
    *out = vdda_;
    return true;
  }

  bool McuTemperatureC(float* out) override {
    *out = mcu_c_;
    return true;
  }

  void SetPin(AnalogId id, float volts) { pin_v_[Index(id)] = volts; }

  // Inverse front ends, so tests speak in physical units.
  void SetTap(AnalogId id, float node_v) { SetPin(id, node_v / cfg::kTapGain); }
  void SetCurrent(AnalogId id, float amps) {
    SetPin(id, amps / cfg::kSenseAmpsPerVolt);
  }
  void SetBseSensor(float sensor_v) {
    SetPin(AnalogId::kBrakePressure, sensor_v / cfg::kBseGain);
  }
  void SetBsePsi(float psi) {
    SetBseSensor(cfg::kBseZeroV + psi / cfg::kBseMaxPsi * cfg::kBseSpanV);
  }

 private:
  float pin_v_[kNumAnalog] = {};
  float vdda_ = 3.3f;
  float mcu_c_ = 30.0f;
};

class Tach final : public TachInputs {
 public:
  uint32_t PulseCount(TachId id) override { return count_[Index(id)]; }
  void AddPulses(TachId id, uint32_t pulses) { count_[Index(id)] += pulses; }

 private:
  uint32_t count_[kNumTach] = {};
};

class CanHealthFake final : public CanHealth {
 public:
  bool BusOff() override { return bus_off_; }
  void Restart() override {
    bus_off_ = false;
    ++restarts_;
  }

  void set_bus_off(bool bus_off) { bus_off_ = bus_off; }
  uint32_t restarts() const { return restarts_; }

 private:
  bool bus_off_ = false;
  uint32_t restarts_ = 0;
};

}  // namespace pdu::fakes
