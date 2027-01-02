#include "sensors.hpp"

#include <cmath>

#include "filters.hpp"

namespace pdu::sensors {
namespace {

constexpr float kKelvinOffset = 273.15f;
constexpr float kT25K = 25.0f + kKelvinOffset;

}  // namespace

float SenseAmps(float pin_v) {
  return pin_v > 0.0f ? pin_v * cfg::kSenseAmpsPerVolt : 0.0f;
}

float TapVolts(float pin_v) {
  return pin_v > 0.0f ? pin_v * cfg::kTapGain : 0.0f;
}

float BseSensorVolts(float pin_v) {
  return pin_v > 0.0f ? pin_v * cfg::kBseGain : 0.0f;
}

bool BseSensorValid(float sensor_v) {
  return sensor_v >= cfg::kBseMinValidV && sensor_v <= cfg::kBseMaxValidV;
}

float BsePsi(float sensor_v) {
  const float psi =
      (sensor_v - cfg::kBseZeroV) / cfg::kBseSpanV * cfg::kBseMaxPsi;
  return Clamp(psi, 0.0f, cfg::kBseMaxPsi);
}

float TempInputVolts(float pin_v) {
  return pin_v > 0.0f ? pin_v * cfg::kTempInputGain : 0.0f;
}

bool NtcTempC(const NtcSensor& sensor, float input_v, float* out_c) {
  // At either rail the NTC is open or shorted, whichever way it's wired.
  if (!NtcFitted(sensor) || input_v <= 0.0f || input_v >= sensor.supply_volts) {
    return false;
  }
  float r_ntc = 0.0f;
  if (sensor.wiring == NtcWiring::kToGround) {
    // The pull-up feeds the NTC and the 30 kΩ input network in parallel:
    //   V = Vs · Rpar / (Rpu + Rpar)  →  Rpar = Rpu · V / (Vs − V)
    const float r_parallel =
        sensor.pullup_ohms * input_v / (sensor.supply_volts - input_v);
    // Peel the input network off: 1/Rntc = 1/Rpar − 1/Rnet. Not positive
    // means the NTC is open (all the current goes into the input network).
    const float g_ntc = 1.0f / r_parallel - 1.0f / cfg::kTempInputOhms;
    if (g_ntc <= 0.0f) {
      return false;
    }
    r_ntc = 1.0f / g_ntc;
  } else {
    // NTC on top, input network below: V = Vs · Rnet / (Rntc + Rnet).
    r_ntc = cfg::kTempInputOhms * (sensor.supply_volts - input_v) / input_v;
  }
  // Beta model: 1/T = 1/T25 + ln(R/R25)/β.
  const float inv_t =
      1.0f / kT25K + std::log(r_ntc / sensor.r25_ohms) / sensor.beta;
  if (inv_t <= 0.0f) {
    return false;
  }
  const float temp_c = 1.0f / inv_t - kKelvinOffset;
  if (temp_c < cfg::kMinValidTempC || temp_c > cfg::kMaxValidTempC) {
    return false;
  }
  *out_c = temp_c;
  return true;
}

}  // namespace pdu::sensors
