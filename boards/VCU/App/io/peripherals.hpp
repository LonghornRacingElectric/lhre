#pragma once

// The contract between Board/ (which wires pins and ADC ranks) and App/
// (which interprets them). Pin names follow the Rev B netlist.

#include <cstddef>
#include <cstdint>

#include "lhal/adc.hpp"
#include "lhal/lhal.hpp"
#include "lhal/uart.hpp"
#include "longhorn/led.hpp"

namespace vcu {

// ADC1 scan ranks (timer-triggered, 16x oversampled, circular DMA). Rev B
// keeps the channel numbers but remaps the signals on them.
enum Adc1Rank : size_t {
  kAdc1Bse1 = 0,      // PC0 BSE1_Filtered, ADC1_IN6
  kAdc1Apps2 = 1,     // PC1 APPS2_Filtered, ADC1_IN7
  kAdc1Bse2 = 2,      // PC2 BSE2_Filtered, ADC1_IN8
  kAdc1Apps1 = 3,     // PC3 APPS1_Filtered, ADC1_IN9
  kAdc1Steering = 4,  // PA3 Steering_Filtered, ADC1_IN4
  kAdc1Vrefint = 5,   // VREFINT
  // Last rank on purpose: VREFINT keeps the same neighbour it had before,
  // and a floating pin here (Rev A has nothing on PB0) cannot disturb it.
  kAdc1ShutdownMid = 6,  // PB0 Shutdown_Mid, ADC1_IN15 (sense only)
  kAdc1Channels = 7,
};

// ADC2 scan ranks.
enum Adc2Rank : size_t {
  kAdc2ShutdownOut = 0,  // PC4 Shutdown_out_S, ADC2_IN5
  kAdc2ShutdownIn = 1,   // PC5 Shutdown_in_S, ADC2_IN11
  kAdc2Channels = 2,
};

// Digital inputs as raw pin levels; App applies polarity.
struct DigitalInputPins {
  lhal::Gpio* b1_disconnect = nullptr;          // PE5, high = asserted
  lhal::Gpio* b1_overvoltage = nullptr;         // PE4
  lhal::Gpio* b2_disconnect = nullptr;          // PE2
  lhal::Gpio* b2_overvoltage = nullptr;         // PE3
  lhal::Gpio* hard_braking = nullptr;           // PE9 Hard_braking_mcu
  lhal::Gpio* any_fault = nullptr;     // PE8
  lhal::Gpio* fault_confirmed = nullptr;        // PE7
  lhal::Gpio* latch_state = nullptr;            // PE10, high = BSPD latched
  lhal::Gpio* linelock_out = nullptr;           // PC7
  lhal::Gpio* motor_power = nullptr;            // PC13
  lhal::Gpio* motor_disconnect = nullptr;       // PE6
  lhal::Gpio* ready_to_drive_switch = nullptr;  // PE11, LOW = pressed
};

struct DigitalOutputPins {
  lhal::Gpio* linelock_ctrl = nullptr;  // PA5, high = request
  lhal::Gpio* amp_shutdown = nullptr;   // PE14, high = amp enabled
  lhal::Gpio* bms_error_led = nullptr;  // PE12, high = LED on
  lhal::Gpio* imd_error_led = nullptr;  // PE13, high = LED on
  lhal::Gpio* crit_stb = nullptr;       // PA10, high = standby
  lhal::Gpio* data_stb = nullptr;       // PA9, high = standby
};

// Board hooks that don't fit a generic LHAL peripheral.
class BoardServices {
 public:
  virtual ~BoardServices() = default;

  // Drives BOOT0trig and resets into the ST ROM bootloader. Does not return
  // on target.
  virtual void EnterBootloader() = 0;
};

// Board-provided peripherals; clock is required, optional devices may be null.
struct Peripherals {
  lhal::Clock* clock = nullptr;
  lhal::CanBus* critical_can = nullptr;  // FDCAN1 (PD0/PD1)
  lhal::CanBus* data_can = nullptr;      // FDCAN2 (PB12/PB13)
  lhal::Uart* debug_uart = nullptr;      // STDC14 VCP (USART3, PC10/PC11)
  lhal::Uart* usb_uart = nullptr;        // USB CDC
  lhal::AdcScan* adc1 = nullptr;         // ranks per Adc1Rank
  lhal::AdcScan* adc2 = nullptr;         // ranks per Adc2Rank
  lhal::WaveformDac* audio_dac = nullptr;
  lhal::Watchdog* watchdog = nullptr;
  lhal::Pwm* led_r = nullptr;  // status RGB, duty = brightness
  lhal::Pwm* led_g = nullptr;
  lhal::Pwm* led_b = nullptr;
  longhorn::RgbLed* status_led = nullptr;
  DigitalInputPins inputs;
  DigitalOutputPins outputs;
  BoardServices* board = nullptr;
  lhal::ResetCause reset_cause = lhal::ResetCause::kUnknown;
  // Factory VREFINT calibration count (12-bit at 3.0 V); 0 = unknown.
  uint16_t vrefint_cal = 0;
};

}  // namespace vcu
