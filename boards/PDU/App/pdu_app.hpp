#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>

#include "FreeRTOS.h"
#include "can_io.hpp"
#include "console.hpp"
#include "cooling.hpp"
#include "filters.hpp"
#include "indicators.hpp"
#include "lhal/lhal.hpp"
#include "longhorn/led.hpp"
#include "longhorn/logger.hpp"
#include "longhorn/shell.hpp"
#include "pdu_can.hpp"
#include "pdu_config.hpp"
#include "pdu_io.hpp"
#include "power_channel.hpp"
#include "semphr.h"
#include "shutdown_monitor.hpp"
#include "task.h"

namespace pdu {

// Everything the application needs from the outside world. On the target
// these are LHAL STM32 adapters and Board/ backends wired up in
// Board/main.cpp; in tests and sims they are host fakes. `clock`, `analog`
// and the channel pins are required; the rest may be null.
struct Peripherals {
  lhal::Clock* clock = nullptr;

  // Per channel, in Channel order: EN (output) and FAULT (input, active low).
  lhal::Gpio* channel_enable[kNumChannels] = {};
  lhal::Gpio* channel_fault_n[kNumChannels] = {};

  AnalogInputs* analog = nullptr;
  TachInputs* tach = nullptr;

  // Fan PWM lines (TIM5). Battery fan bank 1 has none on rev A.
  lhal::Pwm* rad_fans_pwm = nullptr;
  lhal::Pwm* batt_fans2_pwm = nullptr;

  longhorn::RgbLed* status_led = nullptr;

  lhal::CanBus* critical_can = nullptr;
  CanHealth* critical_can_health = nullptr;
  // Energy-meter bus: listened to, never transmitted on.
  lhal::CanBus* emeter_can = nullptr;
  CanHealth* emeter_can_health = nullptr;

  // Shell + logger stream (USB CDC and the ST-LINK VCP, teed, on target).
  lhal::Uart* console = nullptr;

  // Reboots into the ST system bootloader (USB DFU). Firmware built with
  // enable_dfu wires it; it doesn't return.
  void (*enter_bootloader)(void* context) = nullptr;
  void* bootloader_context = nullptr;

  // Feeds the hardware watchdog (cfg::kWatchdogTimeoutMs). Called after
  // every tick while the control step keeps running; the firmware wires it.
  void (*feed_watchdog)(void* context) = nullptr;
  void* watchdog_context = nullptr;

  // The MCU's last reset came from the watchdog, i.e. the firmware hung.
  // Reported in /status and PDU_STATUS until the next reset.
  bool reset_by_watchdog = false;
};

// Values are on the wire (PDU_STATUS).
enum class VehicleMode : uint8_t { kUnknown = 0, kPark = 1, kDrive = 2 };
enum class PduState : uint8_t { kBoot = 0, kRun = 1, kDegraded = 2 };

// Shell override of a channel's request (/ch), for bench bring-up.
enum class Override : uint8_t { kAuto, kOn, kOff };

const char* ToString(VehicleMode mode);
const char* ToString(PduState state);

// Everything the PDU knows, refreshed every control tick. The CAN frames
// are built from it, the shell prints copies of it, tests assert on it.
struct Snapshot {
  uint32_t now_ms = 0;
  PduState pdu_state = PduState::kBoot;
  VehicleMode vehicle_mode = VehicleMode::kUnknown;
  bool reset_by_watchdog = false;

  struct ChannelView {
    bool requested = false;
    bool enabled = false;
    ChannelState state = ChannelState::kOff;
    uint8_t retries = 0;
    Override override_mode = Override::kAuto;
    ChannelMeasurements measured;
  };
  ChannelView channels[kNumChannels];

  ShutdownMonitor::Status shutdown;

  float bse_sensor_v = 0.0f;
  bool bse_valid = false;
  float bse_psi = 0.0f;
  bool brake_light = false;
  bool brake_light_local = false;
  bool brake_light_remote = false;

  TssiOutputs tssi;
  bool linelock_requested = false;

  CoolingInputs cooling_in;
  CoolingOutputs cooling;
  float fan_rpm[kNumTach] = {};

  float loop_coolant_input_v = 0.0f;
  TempReading loop_coolant;
  float ambient_input_v = 0.0f;
  TempReading ambient;
  TempReading mcu;
  bool vdda_valid = false;
  float vdda_v = 0.0f;

  bool lv_bus_present = false;
  float lv_bus_v = 0.0f;
  float load_current_a = 0.0f;

  // CAN view.
  bool vcu_fresh = false;
  bool brake_pedal_fresh = false;
  bool hvc_fresh = false;
  bool hvc_pack_fresh = false;
  bool inverter_fresh = false;
  bool emeter_traffic = false;
  can::VcuState vcu_state;
  can::VcuBrakePedal brake_pedal;
  can::HvcIndicators hvc_indicators;
  can::HvcPackStatus hvc_pack;
  can::InverterTemps1 inverter_temps1;
  can::InverterTemps3 inverter_temps3;
  uint32_t critical_rx_frames = 0;
  uint32_t critical_rx_dropped = 0;
  uint32_t emeter_rx_frames = 0;
  uint32_t emeter_rx_dropped = 0;
  uint32_t tx_sent = 0;
  uint32_t tx_dropped = 0;
  uint32_t critical_bus_offs = 0;
  uint32_t emeter_bus_offs = 0;
};

// PDU application logic. LHAL interfaces, the pdu_io.hpp backends, and the
// raw FreeRTOS API — no ST HAL — so it builds and runs on the host.
//
// One tick (every kTickPeriodMs) drains received CAN frames, runs the
// control step when it's due (every kControlPeriodMs: sense, decide,
// actuate, diagnose), and sends whatever periodic frames are due. Two ways
// to run it:
//   - StartTasks() + vTaskStartScheduler(): a control task runs Tick(), a
//     shell task polls the console, and the logger drains its queue.
//     Firmware, :pdu_sim and :pdu_rtos_test do this.
//   - Step() in a plain loop: no scheduler, timing from `clock`. The
//     deterministic tests (:pdu_app_test) drive a TestClock.
class App {
 public:
  explicit App(const Peripherals& peripherals);

  App(const App&) = delete;
  App& operator=(const App&) = delete;

  // Creates the app's FreeRTOS tasks (statically allocated). Call once,
  // before vTaskStartScheduler(). Task stacks are file-scope statics, so
  // one App per process runs tasks.
  void StartTasks();

  // One iteration of the scheduler-less main loop: shell, Tick, logger.
  void Step();

  // Thread-safe copy of the current state.
  Snapshot snapshot();

  // Unlocked view, for scheduler-less tests.
  const Snapshot& state() const { return state_; }

  longhorn::Logger& logger() { return logger_; }
  uint32_t bootloader_requests() const { return bootloader_requests_; }

 private:
  template <typename Msg>
  struct Mailbox {
    Msg msg;
    uint32_t rx_ms = 0;
    bool seen = false;

    void Store(const Msg& m, uint32_t now_ms) {
      msg = m;
      rx_ms = now_ms;
      seen = true;
    }
    bool Fresh(uint32_t now_ms, uint32_t timeout_ms) const {
      return seen && !lhal::ElapsedMs(now_ms, rx_ms, timeout_ms);
    }
  };

  enum TxSlot : size_t {
    kTxBse3,
    kTxStatus,
    kTxSwitchOutputs,
    kTxLvBattery,
    kTxDiag,
    kTxCurrents,
    kTxVoltages,
    kTxHiShutdown,
    kTxFanSpeeds,
    kTxCooling,
    kTxTemps,
    kNumTxSlots,
  };

  static PowerChannel MakeChannel(const Peripherals& p, size_t index);

  static void OnCriticalRx(void* self, const lhal::CanFrame& frame);
  static void OnEmeterRx(void* self, const lhal::CanFrame& frame);
  static void ControlTaskEntry(void* self);
  static void ShellTaskEntry(void* self);
  [[noreturn]] void ControlTaskLoop();
  [[noreturn]] void ShellTaskLoop();

  void Tick(uint32_t now_ms);
  void DrainCan(uint32_t now_ms);
  void Dispatch(const lhal::CanFrame& frame, uint32_t now_ms);
  void Control(uint32_t now_ms);
  void UpdateTach(uint32_t now_ms);
  void CheckBuses();
  void DriveFanPwm(lhal::Pwm* pwm, bool powered, float target, float* speed);
  void UpdateStatusLed(uint32_t now_ms);
  void LogTransitions(const Snapshot& before, const Snapshot& after);
  void ScheduleTx(uint32_t now_ms);
  lhal::CanFrame BuildFrame(TxSlot slot);
  void HandleBootloaderRequest();

  // Shell.
  void RegisterCommands();
  bool SetOverride(const char* name, Override mode, longhorn::Console& out);
  static void CmdStatus(void* self, longhorn::Console& out, const char* args);
  static void CmdChannels(void* self, longhorn::Console& out, const char* args);
  static void CmdSensors(void* self, longhorn::Console& out, const char* args);
  static void CmdCooling(void* self, longhorn::Console& out, const char* args);
  static void CmdCan(void* self, longhorn::Console& out, const char* args);
  static void CmdChannel(void* self, longhorn::Console& out, const char* args);
  static void CmdClear(void* self, longhorn::Console& out, const char* args);
  static void CmdDfu(void* self, longhorn::Console& out, const char* args);
  static void CmdWatchdogTest(void* self, longhorn::Console& out,
                              const char* args);

  Peripherals p_;

  StaticSemaphore_t state_mutex_storage_;
  SemaphoreHandle_t state_mutex_;
  StaticSemaphore_t uart_mutex_storage_;
  SemaphoreHandle_t uart_mutex_;

  DfuCommandWatcher console_;
  longhorn::Shell shell_;
  longhorn::Logger logger_;

  PowerChannel channels_[kNumChannels];
  Override overrides_[kNumChannels] = {};
  bool clear_latches_ = false;

  Ema filtered_[kNumAnalog];
  ShutdownMonitor shutdown_;
  Debounce bse_invalid_;
  BrakeLightController brake_light_;
  TssiController tssi_;
  CoolingController cooling_;

  FrameRing<64> critical_rx_;
  FrameRing<32> emeter_rx_;
  TxQueue<32> tx_;
  uint32_t tx_next_ms_[kNumTxSlots] = {};
  uint8_t status_counter_ = 0;

  Mailbox<can::VcuState> vcu_state_;
  Mailbox<can::VcuBrakePedal> brake_pedal_;
  Mailbox<can::HvcIndicators> hvc_indicators_;
  Mailbox<can::HvcPackStatus> hvc_pack_;
  Mailbox<can::InverterTemps1> inverter_temps1_;
  Mailbox<can::InverterTemps3> inverter_temps3_;
  uint32_t emeter_last_rx_ms_ = 0;
  bool emeter_seen_ = false;
  uint32_t critical_rx_frames_ = 0;
  uint32_t emeter_rx_frames_ = 0;
  uint32_t critical_bus_offs_ = 0;
  uint32_t emeter_bus_offs_ = 0;
  uint32_t last_critical_bus_off_ms_ = 0;

  uint32_t tach_last_count_[kNumTach] = {};
  uint32_t tach_last_ms_ = 0;
  float fan_rpm_[kNumTach] = {};
  // Speed each PWM fan bank is driven at right now, on its way to the
  // target (see cfg::kFanSoftStartMs).
  float rad_fan_speed_ = 0.0f;
  float batt_fans2_speed_ = 0.0f;

  bool started_ = false;
  uint32_t boot_ms_ = 0;
  uint32_t last_control_ms_ = 0;
  uint32_t ticks_since_control_ = 0;
  uint32_t last_bus_check_ms_ = 0;
  uint32_t led_last_ms_ = 0;

  std::atomic<bool> dfu_requested_{false};
  std::atomic<bool> starve_watchdog_{false};  // /wdtest
  bool bootloader_entered_ = false;
  uint32_t bootloader_requests_ = 0;

  Snapshot state_;
};

}  // namespace pdu
