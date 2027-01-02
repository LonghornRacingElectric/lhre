#pragma once

#include "pdu_config.hpp"

// Pin voltage → physical units for every analog front end on the board.
// Pure functions of the schematic constants in pdu_config.hpp.
namespace pdu::sensors {

// High-side switch SNS pin → load current, amps.
float SenseAmps(float pin_v);

// Output / shutdown-loop tap → the voltage on the tapped node.
float TapVolts(float pin_v);

// BSE pin → the transducer's own output voltage.
float BseSensorVolts(float pin_v);

// Inside the transducer's valid band (not open, shorted, or unpowered).
bool BseSensorValid(float sensor_v);

// Transducer output → brake pressure, psi, clamped to the sensor's range.
float BsePsi(float sensor_v);

// Temperature input pin → the voltage at the connector.
float TempInputVolts(float pin_v);

// Whether an NTC input is wired up to be read at all.
constexpr bool NtcFitted(const NtcSensor& s) {
  return s.wiring == NtcWiring::kFromSupply ||
         (s.wiring == NtcWiring::kToGround && s.pullup_ohms > 0.0f);
}

// Connector voltage → temperature, for either wiring, accounting for the
// board's 30 kΩ input network. False when the reading can't be trusted:
// not fitted, open, shorted, or outside the plausible range.
bool NtcTempC(const NtcSensor& sensor, float input_v, float* out_c);

}  // namespace pdu::sensors
