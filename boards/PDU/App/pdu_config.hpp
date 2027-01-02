#pragma once

#include <cstddef>
#include <cstdint>

#include "pdu_io.hpp"

// Every number that tunes the PDU, in one place. Hardware constants cite the
// rev A schematic (Hardware_2026-2027, Power-Distribution-Unit) or a
// datasheet; behavior constants are starting points to tune on the car.
namespace pdu {

// The ten switched outputs. The order is the wire order of every
// per-channel CAN field (bit i, byte i, nibble i): append, never reorder.
enum class Channel : uint8_t {
  kBoards,
  kPumps,
  kRadFans,
  kBattFans1,
  kBattFans2,
  kLinelock,
  kTssiRed,
  kTssiGreen,
  kBrakeLight,
  kSpare,
};
inline constexpr size_t kNumChannels = 10;
constexpr size_t Index(Channel c) { return static_cast<size_t>(c); }

// Where a channel's high-side switch gets its supply.
enum class ChannelSupply : uint8_t {
  kLvBus,       // the fused 24 V node every other channel shares
  kShutdown15,  // the 10 V buck, which only runs while shutdown leg 15 is live
};

struct ChannelConfig {
  const char* name;  // shell and log spelling
  AnalogId current_sense;
  AnalogId output_sense;
  ChannelSupply supply;
  // ON with less than this is an open load; 0 disables the check (loads
  // that may legitimately draw nothing, e.g. the spare).
  float min_on_current_a;
  // ON with more than this is flagged before the switch's own limit trips.
  float max_on_current_a;
  // After EN rises, inrush may hit the current limit (FAULT asserts) while
  // fans spin up or capacitive loads charge; nothing is judged until then.
  uint32_t inrush_blank_ms;
  // Confirmed switch faults before firmware latches the channel off. 0 means
  // never: the switch's own limit and thermal auto-retry protect it, and the
  // load matters more than the switch (control boards, rules lights).
  uint8_t max_retries;
  // Whether /ch may force it on or off from the shell.
  bool shell_override;
};

// Current limits are I_CL = 100 A·kΩ / R_ILIM (TPS1HTC30-Q1); R_ILIM per
// channel from the netlist: 20k → 5 A, 10k → 10 A, 47k → 2.1 A. The
// over-current warning sits at 90 % of each limit.
inline constexpr ChannelConfig kChannelConfigs[kNumChannels] = {
    // boards: SNS is on PF2, which has no ADC channel (rev A).
    {"boards", AnalogId::kNone, AnalogId::kBoardsVout, ChannelSupply::kLvBus,
     0.0f, 4.5f, 300, 0, false},
    // pumps: output tap is on PD15, which has no ADC channel (rev A).
    {"pumps", AnalogId::kPumpsCurrent, AnalogId::kNone, ChannelSupply::kLvBus,
     0.5f, 9.0f, 1000, 5, true},
    {"rad_fans", AnalogId::kRadFansCurrent, AnalogId::kRadFansVout,
     ChannelSupply::kLvBus, 0.1f, 4.5f, 1500, 5, true},
    {"batt_fans_1", AnalogId::kBattFans1Current, AnalogId::kBattFans1Vout,
     ChannelSupply::kLvBus, 0.1f, 4.5f, 1500, 5, true},
    {"batt_fans_2", AnalogId::kBattFans2Current, AnalogId::kBattFans2Vout,
     ChannelSupply::kLvBus, 0.1f, 4.5f, 1500, 5, true},
    // linelock: SNS (PE2) and output tap (PE3) both lack ADC channels (rev A);
    // only the FAULT pin reports on it.
    {"linelock", AnalogId::kNone, AnalogId::kNone, ChannelSupply::kShutdown15,
     0.0f, 4.5f, 100, 3, true},
    // tssi_red: SNS is on PC15, which has no ADC channel (rev A).
    {"tssi_red", AnalogId::kNone, AnalogId::kTssiRedVout, ChannelSupply::kLvBus,
     0.0f, 1.9f, 50, 0, true},
    {"tssi_green", AnalogId::kTssiGreenCurrent, AnalogId::kTssiGreenVout,
     ChannelSupply::kLvBus, 0.03f, 1.9f, 50, 0, true},
    {"brake_light", AnalogId::kBrakeLightCurrent, AnalogId::kBrakeLightVout,
     ChannelSupply::kLvBus, 0.03f, 1.9f, 50, 0, true},
    {"spare", AnalogId::kSpareCurrent, AnalogId::kSpareVout,
     ChannelSupply::kLvBus, 0.0f, 4.5f, 200, 5, true},
};

// How an NTC thermistor is wired to one of the temperature inputs. The
// inputs are a 10k + 10k series path into a 10k shunt (30 kΩ to GNDA,
// pin = input / 3) with no pull-up on rev A, so the wiring is the harness's
// (or a rework's) call:
enum class NtcWiring : uint8_t {
  kNotFitted,   // ignored rather than trusted
  kToGround,    // NTC to GND: needs a pull-up (pullup_ohms to supply_volts)
                // added on the board or in the harness
  kFromSupply,  // NTC from the connector's +5 V to the input: the board's
                // 30 kΩ network is the bottom of the divider (works as drawn)
};

struct NtcSensor {
  NtcWiring wiring;
  float supply_volts;
  float pullup_ohms;  // kToGround only
  float r25_ohms;
  float beta;
};

namespace cfg {

// --- Scheduling ---
inline constexpr uint32_t kTickPeriodMs = 2;      // CAN RX drain + TX flush
inline constexpr uint32_t kControlPeriodMs = 10;  // sense, decide, actuate
inline constexpr uint32_t kTachWindowMs = 500;    // fan RPM averaging window
inline constexpr uint32_t kBusCheckPeriodMs = 100;
inline constexpr uint32_t kBootMs = 1000;  // status LED stays boot-white

// --- Watchdog ---
// The IWDG resets the MCU when the control task stops feeding it for this
// long (the LSI runs at 29.5–34 kHz, so 235–271 ms in practice). Nothing in
// the control loop blocks; its longest legitimate pause is the 50 ms BOOT0
// charge just before a DFU reset. A reset drops every output for the few ms
// until MX_GPIO_Init(), which beats outputs frozen by hung firmware — a
// closed line lock valve most of all.
inline constexpr uint32_t kWatchdogTimeoutMs = 250;
// Ticks the control step may go without running before the feeding stops,
// so a stalled clock (task alive, outputs frozen) resets the MCU too.
inline constexpr uint32_t kWatchdogMaxTicksWithoutControl = 25;  // 50 ms
static_assert(kWatchdogMaxTicksWithoutControl * kTickPeriodMs >
                  2 * kControlPeriodMs,
              "the feed must survive normal control-step spacing");

// --- Analog front ends ---
// Switch current sense: I_SNS = I_OUT / K_SNS into R_SNS = 400 Ω, with
// K_SNS = 1300 (TPS1HTC30-Q1 typ). The 10k/100n in front of the pin is a
// filter. Full scale (3.3 V) is 10.7 A; a switch fault drives SNS to
// ~3.3 V, so readings are meaningless while FAULT is asserted.
inline constexpr float kSenseAmpsPerVolt = 1300.0f / 400.0f;
// Output and shutdown taps: 10k over 1.3k (24 V → 2.76 V, 28.7 V full scale).
inline constexpr float kTapGain = (10.0f + 1.3f) / 1.3f;
// BSE input: 5.1k over 10k, so a 5 V sensor reads 3.31 V at the pin.
inline constexpr float kBseGain = (5.1f + 10.0f) / 10.0f;
// Temperature inputs: 10k + 10k over 10k.
inline constexpr float kTempInputGain = 3.0f;
inline constexpr float kTempInputOhms = 30000.0f;
// Every analog value is low-passed once per control tick on top of the
// board's RC filters (alpha 0.3 at 100 Hz ≈ 30 ms time constant).
inline constexpr float kAnalogFilterAlpha = 0.3f;

// --- Channel diagnosis ---
// An output tap above this reads as "powered" (24 V bus, 20 V on USB-PD).
inline constexpr float kOutputPresentV = 8.0f;
inline constexpr uint32_t kDiagConfirmMs = 50;  // reported state must settle
// After EN falls, loads with bulk capacitance (the control boards) keep the
// output tap up for a while; don't call that "on while off".
inline constexpr uint32_t kOffSettleMs = 500;
inline constexpr uint32_t kFaultConfirmMs = 100;  // FAULT held this long counts
inline constexpr uint32_t kRetryBaseDelayMs = 1000;  // × retry number
inline constexpr uint32_t kRetryForgiveMs = 10000;   // clean run resets retries

// --- Shutdown loop taps ---
inline constexpr float kShutdownOnV = 12.0f;
inline constexpr float kShutdownOffV = 8.0f;

// --- Brake pressure sensor (BSE 3) ---
// Same transducer law as lhre-2026's VCU and PDU: 0.5–4.5 V = 0–3000 psi.
inline constexpr float kBseZeroV = 0.5f;
inline constexpr float kBseSpanV = 4.0f;
inline constexpr float kBseMaxPsi = 3000.0f;
// Outside this the sensor is open, shorted, or unpowered.
inline constexpr float kBseMinValidV = 0.3f;
inline constexpr float kBseMaxValidV = 4.8f;
inline constexpr uint32_t kBseFaultConfirmMs = 50;
// lhre-2026 VCU: brake light on at 30 psi. Off 10 psi lower so it can't
// flicker on a held pedal.
inline constexpr float kBrakeLightOnPsi = 30.0f;
inline constexpr float kBrakeLightOffPsi = 20.0f;
// The VCU's request is a brightness: brake_light_max_pct (0.30) while
// braking, brake_light_min_pct (0 by default, a dim tail level if set)
// otherwise. This lamp is only on or off, so it's on from here up, the
// "brake light on" threshold lhre-2024's VCU used.
inline constexpr float kVcuBrakeLightOnLevel = 0.1f;

// --- TSSI ---
// Rules: red flashes at 2–5 Hz, 50 % duty, on an IMD or AMS fault.
inline constexpr uint32_t kTssiFlashHalfPeriodMs = 200;  // 2.5 Hz

// --- Status LED ---
// Würth 150505M173300, common anode on 3.3 V (PDU.ioc drives TIM2
// active-low). Board/main.cpp scales every duty written to a colour by its
// factor here: at full drive red (22 Ω, V_F ~2 V) and green (22 Ω, the most
// efficient die) are far brighter than blue (120 Ω, V_F ~3 V on a 3.3 V
// rail), so these balance the colours and set the overall brightness.
// Estimated from the datasheet and resistors: tune by eye.
inline constexpr float kStatusLedRedScale = 0.2f;
inline constexpr float kStatusLedGreenScale = 0.25f;
inline constexpr float kStatusLedBlueScale = 1.0f;
// A channel fault replaces the rainbow with red breathing at this period.
inline constexpr uint32_t kStatusLedBreathPeriodMs = 2000;

// --- CAN receive timeouts ---
inline constexpr uint32_t kVcuStateTimeoutMs = 250;  // sent at 333 Hz
// The line lock valve drops sooner: the VCU–PDU contract asks for it off
// once VCU State is ~50 ms old, so a silent VCU can't hold the rear brakes.
inline constexpr uint32_t kLinelockVcuTimeoutMs = 50;
inline constexpr uint32_t kBrakePedalTimeoutMs = 100;  // sent at 333 Hz
// lhre-2026 PDU used 4 × the 200 ms message timeout for the TSSI.
inline constexpr uint32_t kHvcIndicatorsTimeoutMs = 800;  // sent at 10 Hz
inline constexpr uint32_t kHvcPackTimeoutMs = 1000;       // sent at 10 Hz
inline constexpr uint32_t kInverterTimeoutMs = 1000;      // sent at 10 Hz
inline constexpr uint32_t kEmeterTimeoutMs = 1000;

// --- Cooling ---
// Keep circulating coolant this long after the car leaves drive (heat soak).
inline constexpr uint32_t kAfterrunMs = 60000;
// Pumps and fans stay on this long after their demand drops to zero, so a
// temperature hovering at a threshold doesn't cycle them.
inline constexpr uint32_t kCoolingOffDelayMs = 10000;
// Slowest commanded fan speed; below this many fans stall instead of
// turning slowly.
inline constexpr float kMinFanSpeed = 0.3f;
// Demand ramps (°C where demand starts, °C where it saturates at full).
inline constexpr float kCoolantRampLowC = 35.0f;
inline constexpr float kCoolantRampHighC = 55.0f;
inline constexpr float kInverterModuleRampLowC = 45.0f;
inline constexpr float kInverterModuleRampHighC = 75.0f;
inline constexpr float kMotorWindingRampLowC = 60.0f;
inline constexpr float kMotorWindingRampHighC = 100.0f;
inline constexpr float kBatteryCellRampLowC = 30.0f;
inline constexpr float kBatteryCellRampHighC = 45.0f;
// Fan tach: pulses per revolution (Delta AFB/ CUI CFM fans: 2).
inline constexpr float kRadFanPulsesPerRev = 2.0f;
inline constexpr float kBattFanPulsesPerRev = 2.0f;
// A fan powered and commanded at least this fast, still below the stall RPM
// after the spin-up time, is reported stalled.
inline constexpr float kStallCheckMinSpeed = 0.3f;
inline constexpr float kFanStallRpm = 300.0f;
inline constexpr uint32_t kFanSpinUpMs = 5000;
// Fan soft-start: a PWM fan's speed rises from stopped to full over this
// long, so switching fans on doesn't pull their whole start-up current at
// once (it sagged a current-limited bench supply to 13 V). Slowing down is
// immediate. Shorter than the spin-up time, so the stall check never judges
// a fan that's still ramping.
inline constexpr uint32_t kFanSoftStartMs = 2000;
static_assert(kFanSoftStartMs < kFanSpinUpMs);
// Fan PWM lines are driven through an NMOS that pulls the line low, so the
// fan sees 1 - (MCU duty). Fans read a released (high) line as full speed.
inline constexpr bool kFanPwmInverted = true;

// --- Temperature sensors ---
// lhre-2026's coolant thermistors (TSM): 10 kΩ at 25 °C, β = 3977. Not
// fitted until someone decides how they're wired (see NtcWiring above);
// cooling runs off the inverter's own temperatures meanwhile. To use the
// board as drawn, wire the NTC from J7's +5 V to the input and set
// kFromSupply.
inline constexpr NtcSensor kMotorLoopTempSensor = {NtcWiring::kNotFitted, 5.0f,
                                                   0.0f, 10000.0f, 3977.0f};
inline constexpr NtcSensor kAmbientTempSensor = {NtcWiring::kNotFitted, 5.0f,
                                                 0.0f, 10000.0f, 3977.0f};
inline constexpr float kMinValidTempC = -40.0f;
inline constexpr float kMaxValidTempC = 150.0f;

}  // namespace cfg
}  // namespace pdu
