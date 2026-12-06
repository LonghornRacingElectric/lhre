#pragma once

#include <cstdint>
#include <optional>

#include "FreeRTOS.h"
#include "task.h"

#include "analog_sense.hpp"
#include "asm330lhb.hpp"
#include "battery.hpp"
#include "bms_chain.hpp"
#include "imu_filter.hpp"
#include "lhal/lhal.hpp"
#include "longhorn/led.hpp"
#include "longhorn/shell.hpp"
#include "shutdown_sense.hpp"

namespace hvc {

// Everything the application needs from the outside world. On the target
// these are LHAL STM32 adapters wired up in Board/main.cpp; in tests and
// sims they are LHAL host fakes. `clock` is required; anything left null
// is reported as "not wired" by the shell.
struct Peripherals {
  lhal::Clock* clock = nullptr;
  // Debug shell stream: USB-C CDC, or USART3 on the ST-LINK header.
  lhal::Uart* console = nullptr;

  // RGB status LED, one PWM channel per color. All three or none.
  lhal::Pwm* led_red = nullptr;
  lhal::Pwm* led_green = nullptr;
  lhal::Pwm* led_blue = nullptr;

  // Shutdown sense inputs, high = leg live (see shutdown_sense.hpp).
  lhal::Gpio* leg2 = nullptr;
  lhal::Gpio* leg3 = nullptr;
  lhal::Gpio* leg4 = nullptr;
  lhal::Gpio* leg5 = nullptr;
  lhal::Gpio* leg15 = nullptr;

  // AIR+ is the one contactor the firmware switches; AIR- is always
  // closed and the precharge/discharge relays are hardware.
  lhal::Gpio* air_plus = nullptr;          // out: high closes AIR+ (MOSFET)
  lhal::Gpio* air_plus_closed = nullptr;   // in: AIR+ feedback
  lhal::Gpio* air_minus_closed = nullptr;  // in: AIR- feedback
  lhal::Gpio* bms_error = nullptr;         // out: high trips the BMS relay
  lhal::Gpio* imd_error = nullptr;         // in: latched IMD fault
  lhal::Gpio* lamp_test = nullptr;  // out: mux select, high = solid light

  // ASM330LHB IMU on SPI4 (CS on PE11).
  RegisterBus* imu = nullptr;
  // ADBMS6830 BMB chain on SPI2 (CS on PB13), through the isoSPI bridge.
  BmsChain* bms = nullptr;
  // TS voltage and pack current on ADC2 (analog_sense.hpp).
  SenseAdc* sense_adc = nullptr;
  // Critical CAN bus: FDCAN1 (PD0/PD1), 1 Mbit/s classic. TX only for now.
  lhal::CanBus* critical_can = nullptr;
};

// HVC firmware: the battery state machine (battery.hpp) plus the debug
// shell's per-function commands.
//
// Two loops:
//   - Safety loop (kSafetyPeriodMs, highest app priority): reads every
//     cell, TS, current and the shutdown legs; validates them; runs the
//     5 s fault hold, which drives the BMS error line; runs the state
//     machine, which drives AIR+. The only code that raises a fault or
//     writes those two outputs. Never prints.
//   - Reporting loop (kReportPeriodMs, low priority): prints one
//     block, a line per group (fault, cells, HV, shutdown, outputs...),
//     from the safety loop's latest snapshot, plus one immediately on any
//     state change or fault change. /stream off pauses it.
//
// LHAL interfaces only — no ST HAL — so it compiles and runs on the host
// unchanged.
//
// Two ways to run it:
//   - StartTasks() + vTaskStartScheduler(): one statically-allocated task
//     per periodic activity. Firmware and :hvc_sim do this.
//   - Step() in a plain loop: no scheduler; timing from `clock`. Kept for
//     deterministic unit tests (:hvc_app_test drives a TestClock).
// Both paths call the same underlying logic.
class App {
 public:
  // 50 Hz animation step: smooth to the eye, negligible CPU.
  static constexpr uint32_t kLedPeriodMs = 20;
  // Shell RX poll period; USB CDC buffers 1 KiB between polls.
  static constexpr uint32_t kShellPollMs = 2;
  // Startup light check (HVC-019): lamp test held high this long after
  // boot, then released to the 555 path.
  static constexpr uint32_t kLampTestMs = 3000;
  // Safety loop rate. 50 Hz to start; tune once the BMB read time
  // (bmb_ms in the report line) is measured.
  static constexpr uint32_t kSafetyPeriodMs = 20;
  // Reporting rate (10 Hz).
  static constexpr uint32_t kReportPeriodMs = 100;
  // TEMPORARY, for the current pack, which has a few dead cells: cells
  // reading outside 2.5-4.5 V are skipped. They're left out of the pack
  // sum (which precharge compares TS against) and never fault. Every
  // other fault still applies: counted cells outside 3.0-4.2 V, a BMB not
  // answering, TS sensor. false = a skipped cell is an invalid reading and
  // faults after the 5 s hold, and the pack sum needs all 140 cells.
  static constexpr bool kIgnoreImplausibleCells = true;
  // IMU sample period: ~100 Hz, matching the chip's 104 Hz output rate,
  // so the low-pass filter sees every new sample. /imu
  // prints the latest filtered result instead of touching the bus.
  static constexpr uint32_t kImuPeriodMs = 10;
  // CAN to the VCU. CONTACTOR_STATUS every kCanPeriodMs (100 Hz; the VCU
  // times out at 20 ms, so at most one frame may be missed);
  // INDICATORS_SHUTDOWN_STATUS and BATTERY_CELL_LIMITS every
  // kCanSlowEvery-th send (10 Hz). Sent from the latest safety snapshot,
  // so the frame rate doesn't depend on how long a BMB read takes.
  static constexpr uint32_t kCanPeriodMs = 10;
  static constexpr uint32_t kCanSlowEvery = 10;

  explicit App(const Peripherals& peripherals);

  // Creates the app's FreeRTOS tasks (statically allocated — no heap use).
  // Call once, before vTaskStartScheduler(). The App must outlive the
  // scheduler; on the MCU that means static storage in main(), since the
  // Cortex-M port reclaims main()'s stack when the scheduler starts.
  void StartTasks();

  // One iteration of the scheduler-less main loop. Non-blocking.
  void Step();

  uint32_t led_updates() const { return led_updates_; }

 private:
  // In words, and relative to the platform's minimum (the host simulator
  // port needs page-sized pthread stacks; see
  // drivers/freertos/host/FreeRTOSConfig.h).
  static constexpr configSTACK_DEPTH_TYPE kTaskStackDepth =
      2 * configMINIMAL_STACK_SIZE;
  // The shell runs command handlers on its own stack, and /bms holds the
  // whole chain's response buffers there while the ADBMS library runs.
  // The reporter gets the same for its vsnprintf calls.
  static constexpr configSTACK_DEPTH_TYPE kShellStackDepth =
      4 * configMINIMAL_STACK_SIZE;
  // The safety task runs the ADBMS library (SPI and PEC buffers, heap
  // allocations), and its BMB configure prints the config with float
  // printf, which alone needs ~1 KiB. 2 KiB overflowed on the bench
  // (corrupted the neighbouring tasks; the LED froze white), so it gets
  // 4 KiB. Its big buffers (CellFrame, Snapshot) are members, not locals.
  static constexpr configSTACK_DEPTH_TYPE kSafetyStackDepth =
      8 * configMINIMAL_STACK_SIZE;

  static void LedTaskEntry(void* self);
  static void ShellTaskEntry(void* self);
  static void SafetyTaskEntry(void* self);
  static void ReportTaskEntry(void* self);
  static void ImuTaskEntry(void* self);
  static void CanTaskEntry(void* self);
  [[noreturn]] void LedTaskLoop();
  [[noreturn]] void ShellTaskLoop();
  [[noreturn]] void SafetyTaskLoop();
  [[noreturn]] void ReportTaskLoop();
  [[noreturn]] void ImuTaskLoop();
  [[noreturn]] void CanTaskLoop();
  // One CAN period: CONTACTOR_STATUS, plus the 10 Hz frames when due.
  void SendCan();
  void UpdateLed();
  void UpdateLampTest();
  // Reads one IMU sample (device ID + data), filters it, and publishes the
  // result. Only the IMU task (or Step) calls this, so SPI4 has one user.
  void UpdateImu();
  // One safety-loop pass (see the class comment).
  void SafetyPass();
  // Prints one report block (a line per group) from the latest
  // snapshot, under the console mutex so it never splits a shell
  // response.
  void Report();
  void PrintImu(longhorn::Console& out);

  // Shell commands, one per board function.
  void RegisterCommands();
  void CmdLegs(longhorn::Console& out);
  void CmdAir(longhorn::Console& out, const char* args);
  void CmdBmsError(longhorn::Console& out, const char* args);
  void CmdImd(longhorn::Console& out);
  void CmdImu(longhorn::Console& out);
  void CmdBms(longhorn::Console& out);
  void CmdCells(longhorn::Console& out);
  void CmdStream(longhorn::Console& out, const char* args);

  Legs ReadLegs() const;

  // Everything the safety loop measured and decided on its last pass.
  // Written by the safety loop, copied out by the reporters.
  struct Snapshot {
    uint32_t now_ms = 0;
    BatteryState state = BatteryState::kNotEnergized;
    uint32_t state_ms = 0;
    int32_t precharge_permille = -1;
    bool fault = false;
    bool hold_timing = false;
    uint32_t hold_ms = 0;
    FaultSource pending;  // being timed, or the active fault
    FaultSource last;     // most recent fault, kept after it clears
    CellSummary cells;
    CellFrame frame;
    uint32_t bmb_read_ms = 0;
    bool ts_valid = false;
    int32_t ts_mv = 0;
    bool current_valid = false;
    int32_t current_ma = 0;
    Legs legs;
    int imd_error = -1;
    bool bms_error_cmd = false;
    bool air_plus_cmd = false;
  };
  // Copies the latest snapshot into *out under the snapshot mutex. Each
  // reader passes its own member buffer, so no task holds a Snapshot
  // (~0.4 KiB) on its stack.
  void CopySnapshot(Snapshot* out);

  Peripherals p_;
  // Serializes console output between the shell and the reporter.
  // Declared before shell_, which is constructed with it.
  StaticSemaphore_t console_mutex_control_;
  SemaphoreHandle_t console_mutex_ = nullptr;
  longhorn::Shell shell_;
  std::optional<longhorn::RgbLed> led_;
  Asm330lhb imu_;
  ImuFilter imu_filter_;

  // Latest IMU result, written by UpdateImu and read by the printers.
  struct ImuState {
    bool has_sample = false;  // false until the first successful read
    bool id_read = false;     // false if the ID read itself failed
    uint8_t id = 0;
    ImuSample filtered;
  };
  ImuState LatestImu();
  StaticSemaphore_t imu_mutex_control_;
  SemaphoreHandle_t imu_mutex_ = nullptr;
  ImuState imu_state_;
  uint32_t last_imu_ms_ = 0;
  bool started_ = false;
  uint32_t last_led_ms_ = 0;
  uint32_t led_updates_ = 0;
  // True until the startup lamp test ends.
  bool lamp_test_ = true;
  bool stream_ = true;
  uint32_t last_report_ms_ = 0;
  uint32_t last_safety_ms_ = 0;
  uint32_t last_can_ms_ = 0;
  uint32_t can_sends_ = 0;

  // Safety-loop state (safety loop only).
  uint32_t boot_ms_ = 0;
  FaultHold hold_;
  BatteryStateMachine sm_;
  CodeAverage ts_avg_;
  CodeAverage current_avg_;
  // Configure the BMBs on the next pass: at boot, and after the chain
  // comes back from a comm loss (a power-cycled BMB loses its config).
  bool bms_configure_ = true;
  bool bms_comm_lost_ = false;

  // SPI2 (BMB chain) is shared by the safety loop and /bms.
  StaticSemaphore_t bms_mutex_control_;
  SemaphoreHandle_t bms_mutex_ = nullptr;
  StaticSemaphore_t snapshot_mutex_control_;
  SemaphoreHandle_t snapshot_mutex_ = nullptr;
  Snapshot snapshot_;
  // Per-task scratch, kept off the task stacks (see kSafetyStackDepth).
  CellFrame safety_frame_;  // safety loop only
  Snapshot safety_snap_;    // safety loop only
  Snapshot report_snap_;    // reporting loop only
  Snapshot shell_snap_;     // shell (/cells) only
  Snapshot can_snap_;       // CAN task only
  // Set by the safety loop on a state or fault change; the reporter
  // prints at once instead of waiting for its period.
  volatile bool report_now_ = false;
  TaskHandle_t report_task_ = nullptr;
  char line_[1024];  // the report block (reporting loop only)

  StaticTask_t led_tcb_;
  StackType_t led_stack_[kTaskStackDepth];
  StaticTask_t shell_tcb_;
  StackType_t shell_stack_[kShellStackDepth];
  StaticTask_t safety_tcb_;
  StackType_t safety_stack_[kSafetyStackDepth];
  StaticTask_t report_tcb_;
  StackType_t report_stack_[kShellStackDepth];
  StaticTask_t imu_tcb_;
  StackType_t imu_stack_[kTaskStackDepth];
  StaticTask_t can_tcb_;
  StackType_t can_stack_[kTaskStackDepth];
};

}  // namespace hvc
