#include "hvc_app.hpp"

#include "lhre_can_hvc.hpp"

#include <cstdarg>
#include <cstdio>
#include <cstring>

namespace hvc {
namespace {

// Parses an "on" / "off" argument. Anything else (including no argument)
// leaves `out` unset and returns false, which the commands treat as
// "just report the current state".
bool ParseOnOff(const char* args, bool* out) {
  if (std::strcmp(args, "on") == 0) {
    *out = true;
    return true;
  }
  if (std::strcmp(args, "off") == 0) {
    *out = false;
    return true;
  }
  return false;
}

// A pin's level as 0/1, or -1 when it isn't wired.
int Level(const lhal::Gpio* pin) {
  return pin == nullptr ? -1 : (pin->Read() ? 1 : 0);
}

// A fixed-point value split for "%s%ld.%ld" printing (no float printf in
// the firmware). Carrying the sign separately keeps -0.5 from printing as
// 0.5.
struct Fixed {
  const char* sign;
  long whole;
  long frac;
};

Fixed Split(int32_t value, int32_t scale) {
  const long mag = value < 0 ? -static_cast<long>(value) : value;
  return {value < 0 ? "-" : "", mag / scale, mag % scale};
}

// mdps -> tenths of a degree per second, rounded.
int32_t MdpsToDecidps(int32_t mdps) {
  return (mdps >= 0 ? mdps + 50 : mdps - 50) / 100;
}

// "B3C7" (1-based) for a cell, "B3" for a whole BMB, "TS" for the TS
// sensor, "-" for nothing.
void SourceName(const FaultSource& src, char* out, size_t size) {
  if (src.cause == FaultCause::kNone) {
    std::snprintf(out, size, "-");
  } else if (src.cause == FaultCause::kTsSensor) {
    std::snprintf(out, size, "TS");
  } else if (src.cell < 0) {
    std::snprintf(out, size, "B%d", src.bmb + 1);
  } else {
    std::snprintf(out, size, "B%dC%d", src.bmb + 1, src.cell + 1);
  }
}

void CellName(size_t index, char* out, size_t size) {
  std::snprintf(out, size, "B%uC%u",
                static_cast<unsigned>(index / kCellsPerBmb + 1),
                static_cast<unsigned>(index % kCellsPerBmb + 1));
}

// Appends printf output to a line buffer, never overrunning it.
class LineWriter {
 public:
  LineWriter(char* buf, size_t size) : buf_(buf), size_(size) { buf_[0] = 0; }
  void Add(const char* format, ...) __attribute__((format(printf, 2, 3))) {
    if (len_ + 1 >= size_) {
      return;
    }
    va_list args;
    va_start(args, format);
    const int n = std::vsnprintf(buf_ + len_, size_ - len_, format, args);
    va_end(args);
    if (n > 0) {
      len_ += static_cast<size_t>(n);
      if (len_ > size_ - 1) {
        len_ = size_ - 1;
      }
    }
  }
  size_t len() const { return len_; }

 private:
  char* buf_;
  size_t size_;
  size_t len_ = 0;
};

}  // namespace

App::App(const Peripherals& peripherals)
    : p_(peripherals),
      console_mutex_(xSemaphoreCreateMutexStatic(&console_mutex_control_)),
      shell_(p_.console, p_.clock, "HVC", console_mutex_),
      imu_(p_.imu) {
  // Safe defaults regardless of what bring-up left on the pins.
  if (p_.air_plus != nullptr) {
    p_.air_plus->Write(false);
  }
  if (p_.bms_error != nullptr) {
    p_.bms_error->Write(false);
  }
  if (p_.lamp_test != nullptr) {
    p_.lamp_test->Write(true);  // startup light check (HVC-019)
  }
  if (p_.led_red != nullptr && p_.led_green != nullptr &&
      p_.led_blue != nullptr) {
    led_.emplace(p_.led_red, p_.led_green, p_.led_blue);
  }
  imu_mutex_ = xSemaphoreCreateMutexStatic(&imu_mutex_control_);
  bms_mutex_ = xSemaphoreCreateMutexStatic(&bms_mutex_control_);
  snapshot_mutex_ = xSemaphoreCreateMutexStatic(&snapshot_mutex_control_);
  boot_ms_ = p_.clock->Millis();
  imu_.Init();  // retried from Read() if the chip wasn't up yet
  RegisterCommands();
  shell_.PrintBanner();
}

void App::StartTasks() {
  xTaskCreateStatic(&App::LedTaskEntry, "led", kTaskStackDepth, this,
                    tskIDLE_PRIORITY + 1, led_stack_, &led_tcb_);
  xTaskCreateStatic(&App::ShellTaskEntry, "shell", kShellStackDepth, this,
                    tskIDLE_PRIORITY + 1, shell_stack_, &shell_tcb_);
  report_task_ =
      xTaskCreateStatic(&App::ReportTaskEntry, "report", kShellStackDepth, this,
                        tskIDLE_PRIORITY + 1, report_stack_, &report_tcb_);
  // Above the shell and LED: the filter assumes evenly spaced samples.
  xTaskCreateStatic(&App::ImuTaskEntry, "imu", kTaskStackDepth, this,
                    tskIDLE_PRIORITY + 2, imu_stack_, &imu_tcb_);
  // Above everything: tiny, and the VCU drops TS_ACTIVE if two
  // CONTACTOR_STATUS frames in a row are late.
  xTaskCreateStatic(&App::CanTaskEntry, "can", kTaskStackDepth, this,
                    tskIDLE_PRIORITY + 4, can_stack_, &can_tcb_);
  // Next: nothing else may delay the safety loop.
  xTaskCreateStatic(&App::SafetyTaskEntry, "safety", kSafetyStackDepth, this,
                    tskIDLE_PRIORITY + 3, safety_stack_, &safety_tcb_);
}

void App::LedTaskEntry(void* self) { static_cast<App*>(self)->LedTaskLoop(); }

void App::ShellTaskEntry(void* self) {
  static_cast<App*>(self)->ShellTaskLoop();
}

void App::SafetyTaskEntry(void* self) {
  static_cast<App*>(self)->SafetyTaskLoop();
}

void App::ReportTaskEntry(void* self) {
  static_cast<App*>(self)->ReportTaskLoop();
}

void App::ImuTaskEntry(void* self) { static_cast<App*>(self)->ImuTaskLoop(); }

void App::CanTaskEntry(void* self) { static_cast<App*>(self)->CanTaskLoop(); }

void App::CanTaskLoop() {
  TickType_t last_wake = xTaskGetTickCount();
  for (;;) {
    SendCan();
    vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(kCanPeriodMs));
  }
}

void App::SendCan() {
  if (p_.critical_can == nullptr) {
    return;
  }
  CopySnapshot(&can_snap_);
  const Snapshot& s = can_snap_;

  // CONTACTOR_STATUS (0x131, DLC 4). The VCU goes TS_ACTIVE only on state
  // 2 with both contactor bytes 1. Discharging has no code of its own on
  // the wire, so it goes out as 0 (not energized): AIR+ is open.
  lhre::can::hvc::ContactorStatus contactors;
  switch (s.state) {
    case BatteryState::kPrecharging:
      contactors.hvc_state_machine = 1;
      break;
    case BatteryState::kEnergized:
      contactors.hvc_state_machine = 2;
      break;
    case BatteryState::kNotEnergized:
    case BatteryState::kDischarging:
      contactors.hvc_state_machine = 0;
      break;
  }
  // AIR+ is the contactor the firmware switches (no feedback wired, so its
  // command). AIR- is always closed while the shutdown circuit is live,
  // and the hardware closes the precharge relay whenever SD15 is present.
  contactors.positive_hv_contactor = s.air_plus_cmd;
  contactors.negative_hv_contactor = s.legs.leg15;
  contactors.precharge_contactor = s.legs.leg15;
  p_.critical_can->Send(contactors.ToFrame());

  if (can_sends_++ % kCanSlowEvery == 0) {
    // INDICATORS_SHUTDOWN_STATUS (0x134, DLC 6). Four leg bytes for five
    // sensed legs: SD2, SD3, SD4 and SD15 (SD5 is left out).
    lhre::can::hvc::IndicatorsShutdownStatus shutdown;
    shutdown.bms_error = s.bms_error_cmd;
    shutdown.imd_error = s.imd_error > 0;
    shutdown.shutdown_leg_1 = s.legs.leg2;
    shutdown.shutdown_leg_2 = s.legs.leg3;
    shutdown.shutdown_leg_3 = s.legs.leg4;
    shutdown.shutdown_leg_4 = s.legs.leg15;
    p_.critical_can->Send(shutdown.ToFrame());

    // BATTERY_CELL_LIMITS (0x136, DLC 4): min/max of the counted cells, in
    // 0.0001 V (100 uV) steps. 0 while no cell reads.
    lhre::can::hvc::BatteryCellLimits limits;
    if (s.cells.cells_valid > 0) {
      limits.min_cell_voltage_raw = static_cast<uint16_t>(s.cells.min_uv / 100);
      limits.max_cell_voltage_raw = static_cast<uint16_t>(s.cells.max_uv / 100);
    }
    p_.critical_can->Send(limits.ToFrame());
  }
}

void App::ImuTaskLoop() {
  TickType_t last_wake = xTaskGetTickCount();
  for (;;) {
    UpdateImu();
    vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(kImuPeriodMs));
  }
}

void App::UpdateImu() {
  if (p_.imu == nullptr) {
    return;
  }
  ImuState next = LatestImu();
  next.id_read = imu_.ReadWhoAmI(&next.id);
  ImuSample raw;
  next.has_sample =
      next.id_read && next.id == Asm330lhb::kWhoAmIValue && imu_.Read(&raw);
  if (next.has_sample) {
    next.filtered = imu_filter_.Push(raw);
  }
  const bool lock = xTaskGetSchedulerState() == taskSCHEDULER_RUNNING;
  if (lock) {
    xSemaphoreTake(imu_mutex_, portMAX_DELAY);
  }
  imu_state_ = next;
  if (lock) {
    xSemaphoreGive(imu_mutex_);
  }
}

App::ImuState App::LatestImu() {
  const bool lock = xTaskGetSchedulerState() == taskSCHEDULER_RUNNING;
  if (lock) {
    xSemaphoreTake(imu_mutex_, portMAX_DELAY);
  }
  const ImuState copy = imu_state_;
  if (lock) {
    xSemaphoreGive(imu_mutex_);
  }
  return copy;
}

void App::SafetyTaskLoop() {
  TickType_t last_wake = xTaskGetTickCount();
  for (;;) {
    SafetyPass();
    vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(kSafetyPeriodMs));
  }
}

void App::ReportTaskLoop() {
  for (;;) {
    // Wakes every kReportPeriodMs, or at once when the safety loop flags a
    // state or fault change.
    ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(kReportPeriodMs));
    report_now_ = false;
    if (stream_) {
      Report();
    }
  }
}

void App::SafetyPass() {
  const uint32_t now = p_.clock->Millis();
  const bool rtos = xTaskGetSchedulerState() == taskSCHEDULER_RUNNING;

  // 1. Read: every cell, then TS / current, then the shutdown lines.
  // Every BMB "not ok" until a read says otherwise.
  CellFrame& frame = safety_frame_;
  frame = CellFrame{};
  uint32_t bmb_read_ms = 0;
  if (p_.bms != nullptr) {
    if (rtos) {
      xSemaphoreTake(bms_mutex_, portMAX_DELAY);
    }
    if (bms_configure_) {
      bms_configure_ = false;
      p_.bms->Configure();
    }
    const uint32_t t0 = p_.clock->Millis();
    p_.bms->ReadCells(&frame);
    bmb_read_ms = p_.clock->Millis() - t0;
    if (rtos) {
      xSemaphoreGive(bms_mutex_);
    }
  }
  const CellSummary cells = Summarize(frame);
  bool comm_lost = false;
  for (size_t b = 0; b < kNumBmbs; ++b) {
    comm_lost = comm_lost || !frame.bmb_ok[b];
  }
  if (bms_comm_lost_ && !comm_lost) {
    bms_configure_ = true;  // the chain is back: restore its config
  }
  bms_comm_lost_ = comm_lost;

  if (p_.sense_adc != nullptr) {
    SenseChannel channel = SenseChannel::kTs;
    int32_t code = 0;
    if (p_.sense_adc->Poll(&channel, &code)) {
      (channel == SenseChannel::kTs ? ts_avg_ : current_avg_).Push(now, code);
    }
  }
  const bool ts_valid = ts_avg_.valid(now);
  const int32_t ts_mv = ts_valid ? TsMillivolts(ts_avg_.value()) : 0;
  const bool current_valid = current_avg_.valid(now);
  const int32_t current_ma =
      current_valid ? CurrentMilliamps(current_avg_.value()) : 0;
  const Legs legs = ReadLegs();

  // 2-3. Validate and run the hold timer. Nothing is timed during the
  // startup grace period. With kIgnoreImplausibleCells, cells outside
  // 2.5-4.5 V aren't a fault; everything else is.
  FaultSource bad = cells.comm;
  if (bad.cause == FaultCause::kNone && !kIgnoreImplausibleCells) {
    bad = cells.skipped;
  }
  if (bad.cause == FaultCause::kNone) {
    bad = cells.limit;
  }
  if (bad.cause == FaultCause::kNone && !ts_valid) {
    bad = {FaultCause::kTsSensor, -1, -1};
  }
  if (now - boot_ms_ < kStartupGraceMs) {
    bad = {};
  }
  const bool fault_before = hold_.active();
  hold_.Update(now, bad);

  // 4. A held fault drives the BMS error line; the hardware latch does the
  // rest. The line drops once readings are good again, but the latch
  // stays open until someone presses reset.
  const bool bms_error_cmd = hold_.active();
  if (p_.bms_error != nullptr) {
    p_.bms_error->Write(bms_error_cmd);
  }

  // 5-6. Pack voltage (sum of the cells) and the state machine, which
  // drives AIR+.
  BatteryInputs in;
  in.now_ms = now;
  in.sd15 = legs.leg15;
  in.ts_valid = ts_valid;
  in.ts_mv = ts_mv;
  // Normally the pack sum only counts with all 140 cells read. With
  // kIgnoreImplausibleCells it's the sum of the cells that do read
  // (Summarize leaves out the skipped ones), as long as every BMB
  // answered, so precharge can still finish on a pack with dead cells.
  in.pack_valid =
      kIgnoreImplausibleCells
          ? cells.comm.cause == FaultCause::kNone && cells.cells_valid > 0
          : cells.all_valid;
  in.pack_mv = cells.pack_mv;
  const bool state_changed = sm_.Step(in);
  const bool air_plus_cmd = sm_.air_plus_command();
  if (p_.air_plus != nullptr) {
    p_.air_plus->Write(air_plus_cmd);
  }

  Snapshot& snap = safety_snap_;
  snap.now_ms = now;
  snap.state = sm_.state();
  snap.state_ms = sm_.state_ms(now);
  snap.precharge_permille = PrechargePermille(in);
  snap.fault = hold_.active();
  snap.hold_timing = hold_.timing();
  snap.hold_ms = hold_.held_ms(now);
  snap.pending = hold_.pending();
  snap.last = hold_.last();
  snap.cells = cells;
  snap.frame = frame;
  snap.bmb_read_ms = bmb_read_ms;
  snap.ts_valid = ts_valid;
  snap.ts_mv = ts_mv;
  snap.current_valid = current_valid;
  snap.current_ma = current_ma;
  snap.legs = legs;
  snap.imd_error = Level(p_.imd_error);
  snap.bms_error_cmd = bms_error_cmd;
  snap.air_plus_cmd = air_plus_cmd;
  if (rtos) {
    xSemaphoreTake(snapshot_mutex_, portMAX_DELAY);
  }
  snapshot_ = snap;
  if (rtos) {
    xSemaphoreGive(snapshot_mutex_);
  }

  if (state_changed || hold_.active() != fault_before) {
    report_now_ = true;
    if (rtos && report_task_ != nullptr) {
      xTaskNotifyGive(report_task_);
    }
  }
}

void App::CopySnapshot(Snapshot* out) {
  const bool lock = xTaskGetSchedulerState() == taskSCHEDULER_RUNNING;
  if (lock) {
    xSemaphoreTake(snapshot_mutex_, portMAX_DELAY);
  }
  *out = snapshot_;
  if (lock) {
    xSemaphoreGive(snapshot_mutex_);
  }
}

void App::Report() {
  if (p_.console == nullptr || !p_.console->connected()) {
    return;
  }
  CopySnapshot(&report_snap_);
  const Snapshot& s = report_snap_;
  char pending[8];
  char last[8];
  char vmin_c[8];
  char vmax_c[8];
  SourceName(s.pending, pending, sizeof(pending));
  SourceName(s.last, last, sizeof(last));
  CellName(s.cells.min_index, vmin_c, sizeof(vmin_c));
  CellName(s.cells.max_index, vmax_c, sizeof(vmax_c));
  const Fixed t = Split(static_cast<int32_t>(s.now_ms), 1000);
  const Fixed in_state = Split(static_cast<int32_t>(s.state_ms / 10), 100);
  const Fixed ts = Split(s.ts_mv / 100, 10);
  const Fixed pack = Split(s.cells.pack_mv / 100, 10);
  const Fixed amps = Split(s.current_ma / 10, 100);
  const Fixed vmin = Split(s.cells.min_uv / 1000, 1000);
  const Fixed vmax = Split(s.cells.max_uv / 1000, 1000);
  const Fixed held = Split(static_cast<int32_t>(s.hold_ms / 10), 100);

  // One block per report, one line per group, so a terminal reads at a
  // glance. Values that aren't valid print as "--".
  LineWriter w(line_, sizeof(line_));
  // Header: time and state.
  w.Add("==== t=%ld.%03ld s  %s for %ld.%02ld s", t.whole, t.frac,
        BatteryStateName(s.state), in_state.whole, in_state.frac);
  if (s.state == BatteryState::kEnergized) {
    w.Add(" (%s)", EnergizedMode(s.current_ma));
  }
  w.Add(" ====\r\n");

  // Fault: active, being timed, or none; plus the last one that fired.
  w.Add("Fault    : ");
  if (s.fault) {
    w.Add("ACTIVE %s @ %s (BMS error driven)", FaultCauseName(s.pending.cause),
          pending);
  } else if (s.hold_timing) {
    w.Add("%s @ %s, held %ld.%02ld s of %lu s", FaultCauseName(s.pending.cause),
          pending, held.whole, held.frac,
          static_cast<unsigned long>(kFaultHoldMs / 1000));
  } else {
    w.Add("none");
  }
  if (s.last.cause != FaultCause::kNone) {
    w.Add(" | last: %s @ %s", FaultCauseName(s.last.cause), last);
  }
  w.Add("\r\n");

  // Cells: count, min/max and where, pack total.
  w.Add("Cells    : %u/%u valid", static_cast<unsigned>(s.cells.cells_valid),
        static_cast<unsigned>(kNumCells));
  if (s.cells.cells_valid > 0) {
    w.Add(" | min %s%ld.%03ld V @ %s | max %s%ld.%03ld V @ %s", vmin.sign,
          vmin.whole, vmin.frac, vmin_c, vmax.sign, vmax.whole, vmax.frac,
          vmax_c);
  } else {
    w.Add(" | min -- | max --");
  }
  if (s.cells.all_valid) {
    w.Add(" | pack %s%ld.%ld V", pack.sign, pack.whole, pack.frac);
  } else if (kIgnoreImplausibleCells &&
             s.cells.comm.cause == FaultCause::kNone &&
             s.cells.cells_valid > 0) {
    w.Add(" | pack %s%ld.%ld V (sum of %u)", pack.sign, pack.whole, pack.frac,
          static_cast<unsigned>(s.cells.cells_valid));
  } else {
    w.Add(" | pack --");
  }
  if (s.cells.cells_skipped > 0) {
    char first[8];
    SourceName(s.cells.skipped, first, sizeof(first));
    w.Add(" | %s %u outside 2.5-4.5 V (first %s)",
          kIgnoreImplausibleCells ? "ignoring" : "INVALID:",
          static_cast<unsigned>(s.cells.cells_skipped), first);
  }
  w.Add("\r\n");

  // HV: TS, current, and precharge progress while precharging.
  w.Add("HV       : ");
  if (s.ts_valid) {
    w.Add("TS %s%ld.%ld V", ts.sign, ts.whole, ts.frac);
  } else {
    w.Add("TS --");
  }
  if (s.current_valid) {
    w.Add(" | I %s%ld.%02ld A", amps.sign, amps.whole, amps.frac);
  } else {
    w.Add(" | I --");
  }
  if (s.state == BatteryState::kPrecharging) {
    if (s.precharge_permille >= 0) {
      w.Add(" | precharge %ld.%ld%% of pack",
            static_cast<long>(s.precharge_permille / 10),
            static_cast<long>(s.precharge_permille % 10));
    } else {
      w.Add(" | precharge --");
    }
  }
  w.Add("\r\n");

  // Shutdown circuit inputs.
  w.Add("Shutdown : SD2=%d SD3=%d SD4=%d SD5=%d SD15=%d | IMD=%d\r\n",
        s.legs.leg2, s.legs.leg3, s.legs.leg4, s.legs.leg5, s.legs.leg15,
        s.imd_error);

  // What the firmware is driving.
  w.Add("Outputs  : AIR+ %s | BMS error %s\r\n",
        s.air_plus_cmd ? "CLOSED" : "open", s.bms_error_cmd ? "ON" : "off");

  w.Add("Temps    : not read yet\r\n");
  w.Add("Timing   : BMB read %lu ms\r\n",
        static_cast<unsigned long>(s.bmb_read_ms));

  const bool lock = xTaskGetSchedulerState() == taskSCHEDULER_RUNNING;
  if (lock) {
    xSemaphoreTake(console_mutex_, portMAX_DELAY);
  }
  p_.console->Write(reinterpret_cast<const uint8_t*>(line_), w.len(), 100);
  if (lock) {
    xSemaphoreGive(console_mutex_);
  }
}

void App::LedTaskLoop() {
  TickType_t last_wake = xTaskGetTickCount();
  for (;;) {
    UpdateLed();
    UpdateLampTest();
    vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(kLedPeriodMs));
  }
}

void App::ShellTaskLoop() {
  for (;;) {
    shell_.Poll();
    vTaskDelay(pdMS_TO_TICKS(kShellPollMs));
  }
}

void App::Step() {
  const uint32_t now = p_.clock->Millis();

  // First iteration: backdate the timers so the first update fires
  // immediately instead of one period after boot.
  if (!started_) {
    started_ = true;
    last_led_ms_ = now - kLedPeriodMs;
    last_safety_ms_ = now - kSafetyPeriodMs;
    last_can_ms_ = now - kCanPeriodMs;
    last_report_ms_ = now - kReportPeriodMs;
    last_imu_ms_ = now - kImuPeriodMs;
  }

  if (lhal::ElapsedMs(now, last_safety_ms_, kSafetyPeriodMs)) {
    last_safety_ms_ = now;
    SafetyPass();
  }

  if (lhal::ElapsedMs(now, last_can_ms_, kCanPeriodMs)) {
    last_can_ms_ = now;
    SendCan();
  }

  if (lhal::ElapsedMs(now, last_imu_ms_, kImuPeriodMs)) {
    last_imu_ms_ = now;
    UpdateImu();
  }

  if (lhal::ElapsedMs(now, last_led_ms_, kLedPeriodMs)) {
    last_led_ms_ = now;
    UpdateLed();
    UpdateLampTest();
  }

  if (report_now_ || lhal::ElapsedMs(now, last_report_ms_, kReportPeriodMs)) {
    report_now_ = false;
    last_report_ms_ = now;
    if (stream_) {
      Report();
    }
  }

  // Last, so commands see this step's samples.
  shell_.Poll();
}

void App::UpdateLed() {
  if (led_) {
    led_->Rainbow(kLedPeriodMs / 1000.0f);
    ++led_updates_;
  }
}

void App::UpdateLampTest() {
  if (lamp_test_ && p_.clock->Millis() >= kLampTestMs) {
    lamp_test_ = false;
    if (p_.lamp_test != nullptr) {
      p_.lamp_test->Write(false);
    }
  }
}

void App::RegisterCommands() {
  shell_.AddCommand({"legs", "shutdown legs 2/3/4/5/15 + where it's open",
                     [](void* c, longhorn::Console& out, const char*) {
                       static_cast<App*>(c)->CmdLegs(out);
                     },
                     this});
  shell_.AddCommand({"air", "AIR+ command + AIR+/- feedback",
                     [](void* c, longhorn::Console& out, const char* args) {
                       static_cast<App*>(c)->CmdAir(out, args);
                     },
                     this});
  shell_.AddCommand({"bmserr", "BMS error output",
                     [](void* c, longhorn::Console& out, const char* args) {
                       static_cast<App*>(c)->CmdBmsError(out, args);
                     },
                     this});
  shell_.AddCommand({"imd", "IMD error input",
                     [](void* c, longhorn::Console& out, const char*) {
                       static_cast<App*>(c)->CmdImd(out);
                     },
                     this});
  shell_.AddCommand({"imu", "IMU device ID + one reading",
                     [](void* c, longhorn::Console& out, const char*) {
                       static_cast<App*>(c)->CmdImu(out);
                     },
                     this});
  shell_.AddCommand({"bms", "BMB serial IDs + reconfigure",
                     [](void* c, longhorn::Console& out, const char*) {
                       static_cast<App*>(c)->CmdBms(out);
                     },
                     this});
  shell_.AddCommand({"cells", "all cell voltages from the last safety pass",
                     [](void* c, longhorn::Console& out, const char*) {
                       static_cast<App*>(c)->CmdCells(out);
                     },
                     this});
  shell_.AddCommand({"stream", "[on|off] the 10 Hz report line",
                     [](void* c, longhorn::Console& out, const char* args) {
                       static_cast<App*>(c)->CmdStream(out, args);
                     },
                     this});
}

Legs App::ReadLegs() const {
  Legs legs;
  legs.leg2 = p_.leg2 != nullptr && p_.leg2->Read();
  legs.leg3 = p_.leg3 != nullptr && p_.leg3->Read();
  legs.leg4 = p_.leg4 != nullptr && p_.leg4->Read();
  legs.leg5 = p_.leg5 != nullptr && p_.leg5->Read();
  legs.leg15 = p_.leg15 != nullptr && p_.leg15->Read();
  return legs;
}

void App::CmdLegs(longhorn::Console& out) {
  const Legs legs = ReadLegs();
  out.Printf("leg2=%d leg3=%d leg4=%d leg5=%d leg15=%d", legs.leg2, legs.leg3,
             legs.leg4, legs.leg5, legs.leg15);
  out.Printf("open at: %s", ChainBreakName(Diagnose(legs)));
  if (Inconsistent(legs)) {
    out.Println("WARNING: a leg reads live downstream of a dead one");
  }
}

// /air and /bmserr only report: the safety loop rewrites both outputs on
// every pass from the state machine and the fault hold.
void App::CmdAir(longhorn::Console& out, const char*) {
  out.Printf("AIR+ cmd=%d  AIR+ fb=%d  AIR- fb=%d", Level(p_.air_plus),
             Level(p_.air_plus_closed), Level(p_.air_minus_closed));
}

void App::CmdBmsError(longhorn::Console& out, const char*) {
  out.Printf("bms_error=%d", Level(p_.bms_error));
}

void App::CmdImd(longhorn::Console& out) {
  out.Printf("imd_error=%d", Level(p_.imd_error));
}

void App::PrintImu(longhorn::Console& out) {
  // Device ID is re-read with every sample: it's the one register that
  // tells a dead bus (0x00 / 0xFF) apart from a live chip.
  const ImuState imu = LatestImu();
  if (!imu.id_read) {
    out.Println("IMU: device ID read failed (SPI error)");
    return;
  }
  if (imu.id != Asm330lhb::kWhoAmIValue || !imu.has_sample) {
    out.Printf("IMU: device ID=0x%02X (expect 0x%02X) %s, no data", imu.id,
               Asm330lhb::kWhoAmIValue,
               imu.id == Asm330lhb::kWhoAmIValue ? "OK" : "WRONG");
    return;
  }
  const uint8_t id = imu.id;
  const ImuSample& s = imu.filtered;
  // One line per sample, low-pass filtered (ImuFilter). Tilt (degrees)
  // comes from gravity on the accelerometer, so it holds steady; the gyro
  // is shown as a rotation rate (deg/s), not integrated into an angle,
  // because its uncalibrated offset would drift it.
  const Tilt tilt = TiltFromAccel(s);
  const Fixed roll = Split(tilt.roll_decideg, 10);
  const Fixed pitch = Split(tilt.pitch_decideg, 10);
  const Fixed gx = Split(MdpsToDecidps(s.gyro_mdps[0]), 10);
  const Fixed gy = Split(MdpsToDecidps(s.gyro_mdps[1]), 10);
  const Fixed gz = Split(MdpsToDecidps(s.gyro_mdps[2]), 10);
  const Fixed temp = Split(s.temp_centi_c, 100);
  out.Printf(
      "ID=0x%02X | roll=%s%ld.%ld pitch=%s%ld.%ld deg | "
      "gyro x=%s%ld.%ld y=%s%ld.%ld z=%s%ld.%ld deg/s | "
      "accel x=%ld y=%ld z=%ld mg | T=%s%ld.%02ld C",
      id, roll.sign, roll.whole, roll.frac, pitch.sign, pitch.whole, pitch.frac,
      gx.sign, gx.whole, gx.frac, gy.sign, gy.whole, gy.frac, gz.sign, gz.whole,
      gz.frac, static_cast<long>(s.accel_mg[0]),
      static_cast<long>(s.accel_mg[1]), static_cast<long>(s.accel_mg[2]),
      temp.sign, temp.whole, temp.frac);
}

void App::CmdImu(longhorn::Console& out) {
  if (p_.imu == nullptr) {
    out.Println("IMU not wired");
    return;
  }
  PrintImu(out);
}

void App::CmdBms(longhorn::Console& out) {
  if (p_.bms == nullptr) {
    out.Println("BMS chain not wired");
    return;
  }
  const bool lock = xTaskGetSchedulerState() == taskSCHEDULER_RUNNING;
  if (lock) {
    xSemaphoreTake(bms_mutex_, portMAX_DELAY);
  }
  BmbId ids[kNumBmbs];
  const size_t n = p_.bms->ReadSerialIds(ids, kNumBmbs);
  p_.bms->Configure();  // the library prints what it wrote and read back
  if (lock) {
    xSemaphoreGive(bms_mutex_);
  }
  size_t ok = 0;
  for (size_t i = 0; i < n; ++i) {
    const BmbId& b = ids[i];
    out.Printf("BMB %2u: SID=%02X%02X%02X%02X%02X%02X  cmd_cnt=%u  %s",
               static_cast<unsigned>(i + 1), b.sid[0], b.sid[1], b.sid[2],
               b.sid[3], b.sid[4], b.sid[5],
               static_cast<unsigned>(b.command_counter),
               b.pec_ok ? "PEC OK" : "PEC FAIL");
    if (b.pec_ok) {
      ++ok;
    }
  }
  out.Printf("%u/%u BMBs responded", static_cast<unsigned>(ok),
             static_cast<unsigned>(n));
}

void App::CmdCells(longhorn::Console& out) {
  CopySnapshot(&shell_snap_);
  const Snapshot& s = shell_snap_;
  for (size_t b = 0; b < kNumBmbs; ++b) {
    if (!s.frame.bmb_ok[b]) {
      out.Printf("B%u: no answer / PEC fail", static_cast<unsigned>(b + 1));
      continue;
    }
    char line[longhorn::Console::kBufferSize];
    LineWriter w(line, sizeof(line));
    w.Add("B%u:", static_cast<unsigned>(b + 1));
    for (size_t c = 0; c < kCellsPerBmb; ++c) {
      const Fixed v = Split(CellMicrovolts(s.frame.codes[b][c]) / 1000, 1000);
      w.Add(" %s%ld.%03ld", v.sign, v.whole, v.frac);
    }
    out.Println(line);
  }
  const Fixed pack = Split(s.cells.pack_mv / 100, 10);
  out.Printf("%u/%u valid, pack=%s%ld.%ld V",
             static_cast<unsigned>(s.cells.cells_valid),
             static_cast<unsigned>(kNumCells), pack.sign, pack.whole,
             pack.frac);
}

void App::CmdStream(longhorn::Console& out, const char* args) {
  bool on = false;
  if (ParseOnOff(args, &on)) {
    stream_ = on;
  }
  out.Printf("stream=%d", stream_ ? 1 : 0);
}

}  // namespace hvc
