#pragma once

#include <cstddef>
#include <cstdint>

// Hardware the PDU app needs that //drivers/lhal has no interface for yet:
// ADC readings, fan tach edge counters, and FDCAN bus-off recovery. They live
// here (pure virtual, no ST headers) so App/ stays host-testable; the STM32
// implementations are in Board/, the host fakes in App/pdu_fakes.hpp. If
// another board needs the same thing, promote it to an LHAL interface.
namespace pdu {

// Every analog signal the firmware reads, named by what it measures. Board
// code maps each one to an ADC instance and rank.
//
// Missing on purpose: rev A routes these to pins without an ADC channel, so
// there is nothing to read until the hardware is reworked (see README):
// BOARDS, TSSI_RED and LINELOCK current sense; PUMPS and LINELOCK output
// taps; inverter and radiator coolant temperature; coolant flow.
enum class AnalogId : uint8_t {
  // High-side switch current-sense (SNS) outputs.
  kPumpsCurrent,
  kRadFansCurrent,
  kBattFans1Current,
  kBattFans2Current,
  kTssiGreenCurrent,
  kBrakeLightCurrent,
  kSpareCurrent,
  // Switched-output taps.
  kBoardsVout,
  kRadFansVout,
  kBattFans1Vout,
  kBattFans2Vout,
  kTssiRedVout,
  kTssiGreenVout,
  kBrakeLightVout,
  kSpareVout,
  // Shutdown loop taps.
  kShutdown1,
  kShutdown14,
  kShutdown15,
  // Sensor inputs.
  kBrakePressure,
  kMotorLoopTemp,
  kAmbientTemp,

  kCount,
  kNone = 0xFF,  // a measurement this hardware revision can't make
};
inline constexpr size_t kNumAnalog = static_cast<size_t>(AnalogId::kCount);
constexpr size_t Index(AnalogId id) { return static_cast<size_t>(id); }

class AnalogInputs {
 public:
  virtual ~AnalogInputs() = default;

  // Called once per control step, before the reads, for backends that need
  // upkeep (the STM32 one restarts a converter that overran).
  virtual void Service() {}

  // Latest voltage at the MCU pin, in volts. Never blocks.
  virtual float PinVolts(AnalogId id) = 0;

  // The ADC reference (VDDA) and MCU die temperature, for backends that
  // measure them. Return false when unavailable.
  virtual bool AnalogSupplyVolts(float* /*out*/) { return false; }
  virtual bool McuTemperatureC(float* /*out*/) { return false; }
};

enum class TachId : uint8_t {
  kRadFans,
  kBattFans1,
  kBattFans2,
  kCount,
};
inline constexpr size_t kNumTach = static_cast<size_t>(TachId::kCount);
constexpr size_t Index(TachId id) { return static_cast<size_t>(id); }

class TachInputs {
 public:
  virtual ~TachInputs() = default;

  // Free-running count of tach edges since boot; wraps at 2^32.
  virtual uint32_t PulseCount(TachId id) = 0;
};

// lhal::CanBus has no notion of controller state. FDCAN stops participating
// after bus-off until software restarts it, so the app polls this.
class CanHealth {
 public:
  virtual ~CanHealth() = default;

  virtual bool BusOff() = 0;
  virtual void Restart() = 0;
};

}  // namespace pdu
