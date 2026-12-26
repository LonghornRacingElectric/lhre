#include "pdu_app.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <iterator>

#include "longhorn/console.hpp"
#include "sensors.hpp"

namespace pdu {
namespace {

// Task stacks live here rather than in App: the host simulator port sizes
// them in multiples of a 64 KB minimum, and an App on a test's stack must
// stay small. One App per process starts tasks. Both tasks copy a Snapshot
// (~700 B) and format floats, hence 4 KB each on the MCU.
constexpr configSTACK_DEPTH_TYPE kControlStackDepth =
    8 * configMINIMAL_STACK_SIZE;
constexpr configSTACK_DEPTH_TYPE kShellStackDepth =
    8 * configMINIMAL_STACK_SIZE;
StaticTask_t g_control_tcb;
StackType_t g_control_stack[kControlStackDepth];
StaticTask_t g_shell_tcb;
StackType_t g_shell_stack[kShellStackDepth];

constexpr uint32_t kShellPollMs = 2;
constexpr uint32_t kDegradedAfterBusOffMs = 10000;

// In TxSlot order: BSE 3 at 100 Hz, status at 20 Hz, the rest at 10 Hz.
constexpr uint32_t kTxPeriodMs[] = {10,  50,  100, 100, 100, 100,
                                    100, 100, 100, 100, 100};
// Spread the 10 Hz frames across the period instead of bursting them.
constexpr uint32_t kTxOffsetMs[] = {0, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90};

// Holds a FreeRTOS mutex for a scope, once the scheduler runs (before that,
// and in scheduler-less tests, there is nothing to race with).
class ScopedLock {
 public:
  explicit ScopedLock(SemaphoreHandle_t mutex)
      : mutex_(mutex),
        locked_(mutex != nullptr &&
                xTaskGetSchedulerState() == taskSCHEDULER_RUNNING) {
    if (locked_) {
      xSemaphoreTake(mutex_, portMAX_DELAY);
    }
  }
  ~ScopedLock() {
    if (locked_) {
      xSemaphoreGive(mutex_);
    }
  }
  ScopedLock(const ScopedLock&) = delete;
  ScopedLock& operator=(const ScopedLock&) = delete;

 private:
  SemaphoreHandle_t mutex_;
  bool locked_;
};

// While FAULT is asserted the SNS pin sits at its fault level (~3.3 V, which
// would read as ~10.7 A), so a faulted channel reports no current reading.
uint8_t EncodeAmps(const ChannelMeasurements& m) {
  return m.has_current && !m.fault_asserted
             ? std::min<uint8_t>(can::wire::ToU8(m.current_a, 0.05f), 254)
             : can::kNoReadingU8;
}

uint8_t EncodeVolts(bool has, float volts) {
  return has ? std::min<uint8_t>(can::wire::ToU8(volts, 0.2f), 254)
             : can::kNoReadingU8;
}

int16_t EncodeTemp(const TempReading& t) {
  return t.valid ? can::wire::ToI16(t.c, 0.01f) : can::kNoReadingI16;
}

uint8_t Percent(float fraction) { return can::wire::ToU8(fraction, 0.01f); }

// Bit i: channel i switched on.
uint16_t EnabledBits(const Snapshot& s) {
  uint16_t bits = 0;
  for (size_t i = 0; i < kNumChannels; ++i) {
    if (s.channels[i].enabled) {
      bits |= static_cast<uint16_t>(1u << i);
    }
  }
  return bits;
}

const char* OverrideName(Override o) {
  switch (o) {
    case Override::kAuto:
      return "auto";
    case Override::kOn:
      return "on";
    case Override::kOff:
      return "off";
  }
  return "?";
}

bool Powered(const PowerChannel& channel) {
  return channel.enabled() && !IsFault(channel.state());
}

}  // namespace

const char* ToString(VehicleMode mode) {
  switch (mode) {
    case VehicleMode::kUnknown:
      return "unknown";
    case VehicleMode::kPark:
      return "park";
    case VehicleMode::kDrive:
      return "drive";
  }
  return "?";
}

const char* ToString(PduState state) {
  switch (state) {
    case PduState::kBoot:
      return "boot";
    case PduState::kRun:
      return "run";
    case PduState::kDegraded:
      return "degraded";
  }
  return "?";
}

PowerChannel App::MakeChannel(const Peripherals& p, size_t index) {
  return PowerChannel(kChannelConfigs[index], p.channel_enable[index],
                      p.channel_fault_n[index]);
}

App::App(const Peripherals& peripherals)
    : p_(peripherals),
      state_mutex_(xSemaphoreCreateMutexStatic(&state_mutex_storage_)),
      uart_mutex_(xSemaphoreCreateMutexStatic(&uart_mutex_storage_)),
      console_(p_.console),
      shell_(p_.console != nullptr ? &console_ : nullptr, p_.clock, "PDU",
             uart_mutex_),
      logger_(p_.console != nullptr ? &console_ : nullptr, p_.clock,
              uart_mutex_),
      channels_{MakeChannel(p_, 0), MakeChannel(p_, 1), MakeChannel(p_, 2),
                MakeChannel(p_, 3), MakeChannel(p_, 4), MakeChannel(p_, 5),
                MakeChannel(p_, 6), MakeChannel(p_, 7), MakeChannel(p_, 8),
                MakeChannel(p_, 9)},
      bse_invalid_(cfg::kBseFaultConfirmMs) {
  static_assert(sizeof(kTxPeriodMs) / sizeof(kTxPeriodMs[0]) == kNumTxSlots);
  static_assert(sizeof(kTxOffsetMs) / sizeof(kTxOffsetMs[0]) == kNumTxSlots);
  for (Ema& filter : filtered_) {
    filter.set_alpha(cfg::kAnalogFilterAlpha);
  }
  if (p_.critical_can != nullptr) {
    p_.critical_can->SetRxCallback(&App::OnCriticalRx, this);
  }
  if (p_.emeter_can != nullptr) {
    p_.emeter_can->SetRxCallback(&App::OnEmeterRx, this);
  }
  RegisterCommands();
  shell_.PrintBanner();
}

void App::OnCriticalRx(void* self, const lhal::CanFrame& frame) {
  static_cast<App*>(self)->critical_rx_.Push(frame);
}

void App::OnEmeterRx(void* self, const lhal::CanFrame& frame) {
  static_cast<App*>(self)->emeter_rx_.Push(frame);
}

void App::StartTasks() {
  // Control outranks everything: a late output decision matters, a late log
  // line or shell echo doesn't.
  logger_.StartTask(tskIDLE_PRIORITY + 1);
  xTaskCreateStatic(&App::ControlTaskEntry, "control", kControlStackDepth, this,
                    tskIDLE_PRIORITY + 3, g_control_stack, &g_control_tcb);
  xTaskCreateStatic(&App::ShellTaskEntry, "shell", kShellStackDepth, this,
                    tskIDLE_PRIORITY + 1, g_shell_stack, &g_shell_tcb);
}

void App::ControlTaskEntry(void* self) {
  static_cast<App*>(self)->ControlTaskLoop();
}

void App::ShellTaskEntry(void* self) {
  static_cast<App*>(self)->ShellTaskLoop();
}

void App::ControlTaskLoop() {
  TickType_t last_wake = xTaskGetTickCount();
  for (;;) {
    Tick(p_.clock->Millis());
    vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(cfg::kTickPeriodMs));
  }
}

void App::ShellTaskLoop() {
  for (;;) {
    shell_.Poll();
    vTaskDelay(pdMS_TO_TICKS(kShellPollMs));
  }
}

void App::Step() {
  shell_.Poll();
  Tick(p_.clock->Millis());
  for (size_t i = 0; i < longhorn::Logger::kQueueLength; ++i) {
    if (!logger_.DrainOne(0)) {
      break;
    }
  }
}

Snapshot App::snapshot() {
  ScopedLock lock(state_mutex_);
  return state_;
}

void App::Tick(uint32_t now_ms) {
  {
    ScopedLock lock(state_mutex_);
    if (!started_) {
      started_ = true;
      boot_ms_ = now_ms;
      last_control_ms_ = now_ms - cfg::kControlPeriodMs;  // control at once
      last_bus_check_ms_ = now_ms;
      led_last_ms_ = now_ms;
      tach_last_ms_ = now_ms;
      for (size_t i = 0; i < kNumTach; ++i) {
        tach_last_count_[i] = p_.tach != nullptr
                                  ? p_.tach->PulseCount(static_cast<TachId>(i))
                                  : 0;
      }
      for (size_t i = 0; i < kNumTxSlots; ++i) {
        tx_next_ms_[i] = now_ms + kTxOffsetMs[i];
      }
      if (p_.reset_by_watchdog) {
        logger_.Error("last reset was the watchdog: the firmware hung");
      }
    }

    DrainCan(now_ms);
    if (lhal::ElapsedMs(now_ms, last_control_ms_, cfg::kControlPeriodMs)) {
      last_control_ms_ = now_ms;
      ticks_since_control_ = 0;
      Control(now_ms);
    } else {
      ++ticks_since_control_;
    }
    if (p_.critical_can != nullptr) {
      ScheduleTx(now_ms);
      tx_.Flush(p_.critical_can);
    }
  }
  if (p_.feed_watchdog != nullptr && !starve_watchdog_.load() &&
      ticks_since_control_ <= cfg::kWatchdogMaxTicksWithoutControl) {
    p_.feed_watchdog(p_.watchdog_context);
  }
  HandleBootloaderRequest();
}

void App::DrainCan(uint32_t now_ms) {
  lhal::CanFrame frame;
  while (critical_rx_.Pop(&frame)) {
    ++critical_rx_frames_;
    Dispatch(frame, now_ms);
  }
  while (emeter_rx_.Pop(&frame)) {
    // Protocol not decoded yet: track that the meter is alive.
    ++emeter_rx_frames_;
    emeter_last_rx_ms_ = now_ms;
    emeter_seen_ = true;
  }
}

void App::Dispatch(const lhal::CanFrame& frame, uint32_t now_ms) {
  if (frame.extended_id) {
    return;
  }
  if (can::VcuState::Matches(frame.id) && frame.len >= can::VcuState::kDlc) {
    vcu_state_.Store(can::VcuState::FromFrame(frame), now_ms);
  } else if (can::VcuBrakePedal::Matches(frame.id) &&
             frame.len >= can::VcuBrakePedal::kDlc) {
    brake_pedal_.Store(can::VcuBrakePedal::FromFrame(frame), now_ms);
  } else if (can::HvcIndicators::Matches(frame.id) &&
             frame.len >= can::HvcIndicators::kDlc) {
    hvc_indicators_.Store(can::HvcIndicators::FromFrame(frame), now_ms);
  } else if (can::HvcPackStatus::Matches(frame.id) &&
             frame.len >= can::HvcPackStatus::kDlc) {
    hvc_pack_.Store(can::HvcPackStatus::FromFrame(frame), now_ms);
  } else if (can::InverterTemps1::Matches(frame.id) &&
             frame.len >= can::InverterTemps1::kDlc) {
    inverter_temps1_.Store(can::InverterTemps1::FromFrame(frame), now_ms);
  } else if (can::InverterTemps3::Matches(frame.id) &&
             frame.len >= can::InverterTemps3::kDlc) {
    inverter_temps3_.Store(can::InverterTemps3::FromFrame(frame), now_ms);
  }
}

void App::Control(uint32_t now_ms) {
  Snapshot next = state_;
  next.now_ms = now_ms;
  next.reset_by_watchdog = p_.reset_by_watchdog;

  // --- Sense ---
  p_.analog->Service();
  for (size_t i = 0; i < kNumAnalog; ++i) {
    filtered_[i].Update(p_.analog->PinVolts(static_cast<AnalogId>(i)));
  }
  const auto pin = [this](AnalogId id) { return filtered_[Index(id)].value(); };

  float value = 0.0f;
  next.vdda_valid = p_.analog->AnalogSupplyVolts(&value);
  next.vdda_v = next.vdda_valid ? value : 0.0f;
  next.mcu.valid = p_.analog->McuTemperatureC(&value);
  next.mcu.c = next.mcu.valid ? value : 0.0f;

  next.vcu_fresh = vcu_state_.Fresh(now_ms, cfg::kVcuStateTimeoutMs);
  next.brake_pedal_fresh =
      brake_pedal_.Fresh(now_ms, cfg::kBrakePedalTimeoutMs);
  next.hvc_fresh = hvc_indicators_.Fresh(now_ms, cfg::kHvcIndicatorsTimeoutMs);
  next.hvc_pack_fresh = hvc_pack_.Fresh(now_ms, cfg::kHvcPackTimeoutMs);
  const bool inverter1_fresh =
      inverter_temps1_.Fresh(now_ms, cfg::kInverterTimeoutMs);
  const bool inverter3_fresh =
      inverter_temps3_.Fresh(now_ms, cfg::kInverterTimeoutMs);
  next.inverter_fresh = inverter1_fresh || inverter3_fresh;
  next.emeter_traffic =
      emeter_seen_ &&
      !lhal::ElapsedMs(now_ms, emeter_last_rx_ms_, cfg::kEmeterTimeoutMs);
  next.vcu_state = vcu_state_.msg;
  next.brake_pedal = brake_pedal_.msg;
  next.hvc_indicators = hvc_indicators_.msg;
  next.hvc_pack = hvc_pack_.msg;
  next.inverter_temps1 = inverter_temps1_.msg;
  next.inverter_temps3 = inverter_temps3_.msg;

  // --- Decide ---
  if (!next.vcu_fresh) {
    next.vehicle_mode = VehicleMode::kUnknown;
  } else {
    next.vehicle_mode = vcu_state_.msg.prndl_state == can::VcuState::kDrive
                            ? VehicleMode::kDrive
                            : VehicleMode::kPark;
  }

  next.shutdown =
      shutdown_.Update(sensors::TapVolts(pin(AnalogId::kShutdown1)),
                       sensors::TapVolts(pin(AnalogId::kShutdown14)),
                       sensors::TapVolts(pin(AnalogId::kShutdown15)));

  next.bse_sensor_v = sensors::BseSensorVolts(pin(AnalogId::kBrakePressure));
  next.bse_valid =
      !bse_invalid_.Update(now_ms, !sensors::BseSensorValid(next.bse_sensor_v));
  next.bse_psi = next.bse_valid ? sensors::BsePsi(next.bse_sensor_v) : 0.0f;

  BrakeLightInputs brake;
  brake.bse_valid = next.bse_valid;
  brake.bse_psi = next.bse_psi;
  brake.vcu_fresh = next.brake_pedal_fresh;
  brake.vcu_brake_light = brake_pedal_.msg.brake_light();
  next.brake_light = brake_light_.Update(brake);
  next.brake_light_local = brake_light_.local();
  next.brake_light_remote = brake_light_.remote();

  next.tssi =
      tssi_.Update(now_ms, next.hvc_fresh, hvc_indicators_.msg.imd_error,
                   hvc_indicators_.msg.bms_error);

  // Line lock only on a live command: a silent VCU releases it, on a tighter
  // timeout than the drive/park decision.
  next.linelock_requested =
      vcu_state_.Fresh(now_ms, cfg::kLinelockVcuTimeoutMs) &&
      vcu_state_.msg.line_lock_enabled;

  next.loop_coolant_input_v =
      sensors::TempInputVolts(pin(AnalogId::kMotorLoopTemp));
  next.loop_coolant.valid =
      sensors::NtcTempC(cfg::kMotorLoopTempSensor, next.loop_coolant_input_v,
                        &next.loop_coolant.c);
  if (!next.loop_coolant.valid) {
    next.loop_coolant.c = 0.0f;
  }
  next.ambient_input_v = sensors::TempInputVolts(pin(AnalogId::kAmbientTemp));
  next.ambient.valid = sensors::NtcTempC(cfg::kAmbientTempSensor,
                                         next.ambient_input_v, &next.ambient.c);
  if (!next.ambient.valid) {
    next.ambient.c = 0.0f;
  }

  UpdateTach(now_ms);
  std::copy(std::begin(fan_rpm_), std::end(fan_rpm_), std::begin(next.fan_rpm));

  CoolingInputs cooling;
  cooling.vehicle_drive = next.vehicle_mode == VehicleMode::kDrive;
  cooling.loop_coolant = next.loop_coolant;
  cooling.loop_coolant_fault =
      sensors::NtcFitted(cfg::kMotorLoopTempSensor) && !next.loop_coolant.valid;
  if (inverter3_fresh) {
    cooling.inverter_coolant = {true, inverter_temps3_.msg.coolant_raw * 0.1f};
    cooling.motor_winding = {true, inverter_temps3_.msg.motor_raw * 0.1f};
  }
  if (inverter1_fresh) {
    cooling.inverter_module = {true, inverter_temps1_.msg.hottest_module()};
  }
  if (next.hvc_pack_fresh) {
    cooling.battery_cell_max = {
        true, static_cast<float>(hvc_pack_.msg.cell_top_temp)};
  }
  cooling.rad_fans_rpm = fan_rpm_[Index(TachId::kRadFans)];
  cooling.batt_fans1_rpm = fan_rpm_[Index(TachId::kBattFans1)];
  cooling.batt_fans2_rpm = fan_rpm_[Index(TachId::kBattFans2)];
  cooling.rad_fans_powered = Powered(channels_[Index(Channel::kRadFans)]);
  cooling.batt_fans1_powered = Powered(channels_[Index(Channel::kBattFans1)]);
  cooling.batt_fans2_powered = Powered(channels_[Index(Channel::kBattFans2)]);
  next.cooling_in = cooling;
  next.cooling = cooling_.Update(now_ms, cooling);

  bool request[kNumChannels] = {};
  request[Index(Channel::kBoards)] = true;  // the rest of the car runs off it
  request[Index(Channel::kPumps)] = next.cooling.pumps;
  request[Index(Channel::kRadFans)] = next.cooling.rad_fans;
  request[Index(Channel::kBattFans1)] = next.cooling.batt_fans1;
  request[Index(Channel::kBattFans2)] = next.cooling.batt_fans2;
  request[Index(Channel::kLinelock)] = next.linelock_requested;
  request[Index(Channel::kTssiRed)] = next.tssi.red;
  request[Index(Channel::kTssiGreen)] = next.tssi.green;
  request[Index(Channel::kBrakeLight)] = next.brake_light;
  request[Index(Channel::kSpare)] = false;
  for (size_t i = 0; i < kNumChannels; ++i) {
    if (!kChannelConfigs[i].shell_override) {
      continue;
    }
    if (overrides_[i] == Override::kOn) {
      request[i] = true;
    } else if (overrides_[i] == Override::kOff) {
      request[i] = false;
    }
  }

  if (clear_latches_) {
    clear_latches_ = false;
    for (PowerChannel& channel : channels_) {
      channel.ClearLatch();
    }
  }

  // --- LV bus ---
  // No tap on the 24 V node itself: infer it from the outputs that are
  // switched on, plus shutdown leg 1 (the loop is fed from LV).
  bool lv_present = next.shutdown.energized[0];
  float lv_v = lv_present ? next.shutdown.leg_v[0] : 0.0f;
  for (size_t i = 0; i < kNumChannels; ++i) {
    const ChannelConfig& config = kChannelConfigs[i];
    if (config.output_sense == AnalogId::kNone ||
        config.supply != ChannelSupply::kLvBus || !channels_[i].enabled()) {
      continue;
    }
    const float vout = sensors::TapVolts(pin(config.output_sense));
    if (vout >= cfg::kOutputPresentV) {
      lv_present = true;
      lv_v = std::max(lv_v, vout);
    }
  }
  next.lv_bus_present = lv_present;
  next.lv_bus_v = lv_v;

  // --- Actuate + diagnose ---
  float load_a = 0.0f;
  for (size_t i = 0; i < kNumChannels; ++i) {
    const ChannelConfig& config = kChannelConfigs[i];
    ChannelMeasurements m;
    m.fault_asserted = channels_[i].ReadFault();
    if (config.current_sense != AnalogId::kNone) {
      m.has_current = true;
      m.current_a = sensors::SenseAmps(pin(config.current_sense));
    }
    if (config.output_sense != AnalogId::kNone) {
      m.has_vout = true;
      m.vout_v = sensors::TapVolts(pin(config.output_sense));
    }
    m.supply_ok = config.supply == ChannelSupply::kLvBus
                      ? lv_present
                      : next.shutdown.energized[2];
    // While FAULT is asserted the SNS pin sits at its fault level, not a
    // current reading.
    if (m.has_current && channels_[i].enabled() && !m.fault_asserted) {
      load_a += m.current_a;
    }

    channels_[i].Update(now_ms, request[i], m);

    Snapshot::ChannelView& view = next.channels[i];
    view.requested = request[i];
    view.enabled = channels_[i].enabled();
    view.state = channels_[i].state();
    view.retries = channels_[i].retries();
    view.override_mode = overrides_[i];
    view.measured = m;
  }
  next.load_current_a = load_a;

  // A fan channel switched on by an override runs flat out (after its
  // soft-start, like any other).
  DriveFanPwm(p_.rad_fans_pwm, channels_[Index(Channel::kRadFans)].enabled(),
              next.cooling.rad_fans ? next.cooling.rad_fan_speed : 1.0f,
              &rad_fan_speed_);
  DriveFanPwm(p_.batt_fans2_pwm,
              channels_[Index(Channel::kBattFans2)].enabled(),
              next.cooling.batt_fans2 ? next.cooling.batt_fan_speed : 1.0f,
              &batt_fans2_speed_);

  if (lhal::ElapsedMs(now_ms, last_bus_check_ms_, cfg::kBusCheckPeriodMs)) {
    last_bus_check_ms_ = now_ms;
    CheckBuses();
  }

  bool latched = false;
  for (const PowerChannel& channel : channels_) {
    latched = latched || channel.state() == ChannelState::kLatchedOff;
  }
  const bool recent_bus_off =
      critical_bus_offs_ > 0 &&
      !lhal::ElapsedMs(now_ms, last_critical_bus_off_ms_,
                       kDegradedAfterBusOffMs);
  if (!lhal::ElapsedMs(now_ms, boot_ms_, cfg::kBootMs)) {
    next.pdu_state = PduState::kBoot;
  } else if (latched || recent_bus_off) {
    next.pdu_state = PduState::kDegraded;
  } else {
    next.pdu_state = PduState::kRun;
  }

  next.critical_rx_frames = critical_rx_frames_;
  next.critical_rx_dropped = critical_rx_.dropped();
  next.emeter_rx_frames = emeter_rx_frames_;
  next.emeter_rx_dropped = emeter_rx_.dropped();
  next.tx_sent = tx_.sent();
  next.tx_dropped = tx_.dropped();
  next.critical_bus_offs = critical_bus_offs_;
  next.emeter_bus_offs = emeter_bus_offs_;

  LogTransitions(state_, next);
  state_ = next;
  UpdateStatusLed(now_ms);
}

void App::UpdateTach(uint32_t now_ms) {
  if (p_.tach == nullptr ||
      !lhal::ElapsedMs(now_ms, tach_last_ms_, cfg::kTachWindowMs)) {
    return;
  }
  const float window_min =
      static_cast<float>(now_ms - tach_last_ms_) / 60000.0f;
  tach_last_ms_ = now_ms;
  for (size_t i = 0; i < kNumTach; ++i) {
    const uint32_t count = p_.tach->PulseCount(static_cast<TachId>(i));
    const uint32_t pulses = count - tach_last_count_[i];
    tach_last_count_[i] = count;
    const float pulses_per_rev = static_cast<TachId>(i) == TachId::kRadFans
                                     ? cfg::kRadFanPulsesPerRev
                                     : cfg::kBattFanPulsesPerRev;
    fan_rpm_[i] = static_cast<float>(pulses) / pulses_per_rev / window_min;
  }
}

void App::CheckBuses() {
  const uint32_t now_ms = p_.clock->Millis();
  if (p_.critical_can_health != nullptr && p_.critical_can_health->BusOff()) {
    ++critical_bus_offs_;
    last_critical_bus_off_ms_ = now_ms;
    p_.critical_can_health->Restart();
    logger_.Error("critical CAN bus-off (#%lu), restarted",
                  static_cast<unsigned long>(critical_bus_offs_));
  }
  if (p_.emeter_can_health != nullptr && p_.emeter_can_health->BusOff()) {
    ++emeter_bus_offs_;
    p_.emeter_can_health->Restart();
    logger_.Warning("e-meter CAN bus-off (#%lu), restarted",
                    static_cast<unsigned long>(emeter_bus_offs_));
  }
}

void App::DriveFanPwm(lhal::Pwm* pwm, bool powered, float target,
                      float* speed) {
  if (!powered) {
    *speed = 0.0f;  // the next switch-on soft-starts from stopped
    if (pwm != nullptr) {
      // Gate low: the NMOS is off and draws nothing.
      pwm->SetDuty(0.0f);
    }
    return;
  }
  // Speed up by at most one tick's share of the soft-start time, so a fan
  // never pulls its whole start-up current at once; slow down at once.
  constexpr float kMaxRisePerTick = static_cast<float>(cfg::kControlPeriodMs) /
                                    static_cast<float>(cfg::kFanSoftStartMs);
  *speed = std::min(Clamp(target, 0.0f, 1.0f), *speed + kMaxRisePerTick);
  if (pwm != nullptr) {
    pwm->SetDuty(cfg::kFanPwmInverted ? 1.0f - *speed : *speed);
  }
}

void App::UpdateStatusLed(uint32_t now_ms) {
  const float dt_s = static_cast<float>(now_ms - led_last_ms_) / 1000.0f;
  led_last_ms_ = now_ms;
  if (p_.status_led == nullptr ||
      !lhal::ElapsedMs(now_ms, boot_ms_, cfg::kBootMs)) {
    return;  // boot-white until then (RgbLed's constructor)
  }
  bool fault = false;
  for (const Snapshot::ChannelView& view : state_.channels) {
    fault = fault || IsFault(view.state);
  }
  if (!fault) {
    // Running: the smooth rainbow every lhre board shows. It never stops, so
    // a frozen colour means a hung board.
    p_.status_led->Rainbow(dt_s);
    return;
  }
  // A channel fault: red, breathing smoothly between 10 % and full.
  constexpr float kTwoPi = 6.2831853f;
  const float phase =
      static_cast<float>(now_ms % cfg::kStatusLedBreathPeriodMs) /
      static_cast<float>(cfg::kStatusLedBreathPeriodMs);
  const float level = 0.55f - 0.45f * std::cos(kTwoPi * phase);
  p_.status_led->Set(0.5f * level, 0.0f, 0.0f);
}

void App::LogTransitions(const Snapshot& before, const Snapshot& after) {
  if (after.vehicle_mode != before.vehicle_mode) {
    logger_.Info("vehicle: %s -> %s", ToString(before.vehicle_mode),
                 ToString(after.vehicle_mode));
  }
  if (after.tssi.state != before.tssi.state) {
    logger_.Log(after.tssi.state == TssiState::kFault
                    ? longhorn::Logger::Level::kError
                    : longhorn::Logger::Level::kInfo,
                "tssi: %s -> %s", ToString(before.tssi.state),
                ToString(after.tssi.state));
  }
  if (after.cooling.state != before.cooling.state) {
    logger_.Info("cooling: %s -> %s", ToString(before.cooling.state),
                 ToString(after.cooling.state));
  }
  if (after.shutdown.segment != before.shutdown.segment) {
    logger_.Info("shutdown: %s", ToString(after.shutdown.segment));
  }
  if (after.bse_valid != before.bse_valid) {
    if (after.bse_valid) {
      logger_.Success("BSE 3 sensor ok");
    } else {
      logger_.Error("BSE 3 sensor out of range (%.2f V)",
                    static_cast<double>(after.bse_sensor_v));
    }
  }
  for (size_t i = 0; i < kNumChannels; ++i) {
    const ChannelState was = before.channels[i].state;
    const ChannelState is = after.channels[i].state;
    if (was == is) {
      continue;
    }
    if (IsFault(is)) {
      logger_.Error("%s: %s -> %s", kChannelConfigs[i].name, ToString(was),
                    ToString(is));
    } else if (IsWarning(is)) {
      logger_.Warning("%s: %s -> %s", kChannelConfigs[i].name, ToString(was),
                      ToString(is));
    } else if (IsFault(was) || IsWarning(was)) {
      logger_.Success("%s: %s -> %s", kChannelConfigs[i].name, ToString(was),
                      ToString(is));
    }
  }
  const bool stalls[] = {after.cooling.rad_fans_stalled,
                         after.cooling.batt_fans1_stalled,
                         after.cooling.batt_fans2_stalled};
  const bool were_stalled[] = {before.cooling.rad_fans_stalled,
                               before.cooling.batt_fans1_stalled,
                               before.cooling.batt_fans2_stalled};
  const char* const fans[] = {"rad_fans", "batt_fans_1", "batt_fans_2"};
  for (size_t i = 0; i < 3; ++i) {
    if (stalls[i] && !were_stalled[i]) {
      logger_.Error("%s: powered but not spinning (tach)", fans[i]);
    }
  }
  if (after.vcu_fresh != before.vcu_fresh) {
    logger_.Log(after.vcu_fresh ? longhorn::Logger::Level::kSuccess
                                : longhorn::Logger::Level::kWarning,
                "VCU %s", after.vcu_fresh ? "online" : "timed out");
  }
  if (after.hvc_fresh != before.hvc_fresh) {
    logger_.Log(after.hvc_fresh ? longhorn::Logger::Level::kSuccess
                                : longhorn::Logger::Level::kWarning,
                "HVC %s", after.hvc_fresh ? "online" : "timed out");
  }
}

void App::ScheduleTx(uint32_t now_ms) {
  for (size_t i = 0; i < kNumTxSlots; ++i) {
    if (static_cast<int32_t>(now_ms - tx_next_ms_[i]) < 0) {
      continue;
    }
    tx_.Enqueue(BuildFrame(static_cast<TxSlot>(i)));
    tx_next_ms_[i] += kTxPeriodMs[i];
    if (static_cast<int32_t>(now_ms - tx_next_ms_[i]) >= 0) {
      tx_next_ms_[i] = now_ms + kTxPeriodMs[i];  // fell behind: resync
    }
  }
}

lhal::CanFrame App::BuildFrame(TxSlot slot) {
  const Snapshot& s = state_;
  switch (slot) {
    case kTxBse3: {
      can::PduBse3 msg;
      msg.set_brake_pressure(s.bse_psi);
      return msg.ToFrame();
    }
    case kTxStatus: {
      can::PduStatus msg;
      msg.pdu_state = static_cast<uint8_t>(s.pdu_state);
      msg.flags = (s.vcu_fresh ? can::PduStatus::kVcuFresh : 0) |
                  (s.hvc_fresh ? can::PduStatus::kHvcFresh : 0) |
                  (s.inverter_fresh ? can::PduStatus::kInverterFresh : 0) |
                  (s.emeter_traffic ? can::PduStatus::kEmeterTraffic : 0) |
                  (s.brake_light ? can::PduStatus::kBrakeLightOn : 0) |
                  (!s.bse_valid ? can::PduStatus::kBseFault : 0) |
                  (s.lv_bus_present ? can::PduStatus::kLvBusPresent : 0) |
                  (s.reset_by_watchdog ? can::PduStatus::kWatchdogReset : 0);
      msg.enabled_bits = EnabledBits(s);
      for (size_t i = 0; i < kNumChannels; ++i) {
        if (IsFault(s.channels[i].state)) {
          msg.fault_bits |= static_cast<uint16_t>(1u << i);
        }
      }
      msg.vehicle_mode = static_cast<uint8_t>(s.vehicle_mode);
      msg.tssi_state = static_cast<uint8_t>(s.tssi.state);
      msg.cooling_state = static_cast<uint8_t>(s.cooling.state);
      msg.counter = status_counter_++;
      return msg.ToFrame();
    }
    case kTxSwitchOutputs: {
      can::PduSwitchOutputs msg;
      msg.enabled_bits = EnabledBits(s);
      return msg.ToFrame();
    }
    case kTxLvBattery: {
      can::PduLvBattery msg;
      msg.voltage_raw = can::wire::ToU16(s.lv_bus_v, 0.01f);
      msg.current_raw = can::wire::ToI16(s.load_current_a, 0.01f);
      return msg.ToFrame();
    }
    case kTxCooling: {
      const CoolingOutputs& c = s.cooling;
      can::PduCooling msg;
      msg.state = static_cast<uint8_t>(c.state);
      msg.flags =
          (c.pumps ? can::PduCooling::kPumps : 0) |
          (c.rad_fans ? can::PduCooling::kRadFans : 0) |
          (c.batt_fans1 ? can::PduCooling::kBattFans1 : 0) |
          (c.batt_fans2 ? can::PduCooling::kBattFans2 : 0) |
          (c.loop_blind ? can::PduCooling::kLoopBlind : 0) |
          (c.battery_blind ? can::PduCooling::kBatteryBlind : 0) |
          (c.rad_fans_stalled ? can::PduCooling::kRadFansStalled : 0) |
          (c.batt_fans1_stalled ? can::PduCooling::kBattFans1Stalled : 0) |
          (c.batt_fans2_stalled ? can::PduCooling::kBattFans2Stalled : 0);
      msg.rad_fan_speed_pct = Percent(c.rad_fan_speed);
      msg.batt_fan_speed_pct = Percent(c.batt_fan_speed);
      msg.loop_demand_pct = Percent(c.loop_demand);
      msg.battery_demand_pct = Percent(c.battery_demand);
      return msg.ToFrame();
    }
    case kTxTemps: {
      can::PduTemps msg;
      msg.loop_coolant_raw = EncodeTemp(s.loop_coolant);
      msg.ambient_raw = EncodeTemp(s.ambient);
      msg.mcu_raw = EncodeTemp(s.mcu);
      return msg.ToFrame();
    }
    case kTxDiag: {
      can::PduChannelDiag msg;
      for (size_t i = 0; i < kNumChannels; ++i) {
        msg.state[i] = static_cast<uint8_t>(s.channels[i].state);
      }
      return msg.ToFrame();
    }
    case kTxCurrents: {
      can::PduChannelCurrents msg;
      for (size_t i = 0; i < 8; ++i) {
        msg.current_raw[i] = EncodeAmps(s.channels[i].measured);
      }
      return msg.ToFrame();
    }
    case kTxVoltages: {
      can::PduChannelVoltages msg;
      for (size_t i = 0; i < 8; ++i) {
        msg.vout_raw[i] = EncodeVolts(s.channels[i].measured.has_vout,
                                      s.channels[i].measured.vout_v);
      }
      return msg.ToFrame();
    }
    case kTxHiShutdown: {
      can::PduChannelsHiShutdown msg;
      for (size_t i = 0; i < 2; ++i) {
        const ChannelMeasurements& m = s.channels[8 + i].measured;
        msg.current_raw[i] = EncodeAmps(m);
        msg.vout_raw[i] = EncodeVolts(m.has_vout, m.vout_v);
      }
      for (size_t i = 0; i < ShutdownMonitor::kNumLegs; ++i) {
        msg.shutdown_raw[i] = EncodeVolts(true, s.shutdown.leg_v[i]);
        if (s.shutdown.energized[i]) {
          msg.shutdown_energized |= static_cast<uint8_t>(1u << i);
        }
      }
      msg.shutdown_segment = static_cast<uint8_t>(s.shutdown.segment);
      return msg.ToFrame();
    }
    case kTxFanSpeeds: {
      can::PduFanSpeeds msg;
      msg.rad_fans_rpm =
          can::wire::ToU16(s.fan_rpm[Index(TachId::kRadFans)], 1.0f);
      msg.batt_fans1_rpm =
          can::wire::ToU16(s.fan_rpm[Index(TachId::kBattFans1)], 1.0f);
      msg.batt_fans2_rpm =
          can::wire::ToU16(s.fan_rpm[Index(TachId::kBattFans2)], 1.0f);
      return msg.ToFrame();
    }
    case kNumTxSlots:
      break;
  }
  return lhal::CanFrame{};
}

void App::HandleBootloaderRequest() {
  if (bootloader_entered_ || !(console_.triggered() || dfu_requested_.load())) {
    return;
  }
  bootloader_entered_ = true;
  ++bootloader_requests_;
  logger_.Warning("rebooting into the ST bootloader (USB DFU)");
  if (p_.enter_bootloader != nullptr) {
    p_.enter_bootloader(p_.bootloader_context);
  }
}

// --- Shell ---

void App::RegisterCommands() {
  shell_.AddCommand({"status", "mode, TSSI, brake, shutdown, LV, cooling, CAN",
                     &App::CmdStatus, this});
  shell_.AddCommand({"channels", "every output: request, state, I, V",
                     &App::CmdChannels, this});
  shell_.AddCommand(
      {"sensors", "analog inputs and fan speeds", &App::CmdSensors, this});
  shell_.AddCommand(
      {"cooling", "cooling inputs, demand, outputs", &App::CmdCooling, this});
  shell_.AddCommand(
      {"can", "bus traffic, freshness, last values", &App::CmdCan, this});
  shell_.AddCommand({"ch", "<name|all> on|off|auto: override outputs",
                     &App::CmdChannel, this});
  shell_.AddCommand(
      {"clear", "re-arm latched-off outputs", &App::CmdClear, this});
  shell_.AddCommand(
      {"dfu", "reboot into the USB DFU bootloader", &App::CmdDfu, this});
  shell_.AddCommand({"wdtest", "stop feeding the watchdog: proves it resets",
                     &App::CmdWatchdogTest, this});
}

void App::CmdStatus(void* self, longhorn::Console& out, const char*) {
  const Snapshot s = static_cast<App*>(self)->snapshot();
  out.Printf("pdu %s | vehicle %s | uptime %lu ms%s", ToString(s.pdu_state),
             ToString(s.vehicle_mode), static_cast<unsigned long>(s.now_ms),
             s.reset_by_watchdog ? " | LAST RESET: WATCHDOG" : "");
  out.Printf(
      "tssi %s (red %d green %d) | brake light %d (bse %d, vcu %d) | "
      "linelock %d",
      ToString(s.tssi.state), s.tssi.red, s.tssi.green, s.brake_light,
      s.brake_light_local, s.brake_light_remote, s.linelock_requested);
  out.Printf("shutdown %s (leg1 %.1f V, leg14 %.1f V, leg15 %.1f V)",
             ToString(s.shutdown.segment),
             static_cast<double>(s.shutdown.leg_v[0]),
             static_cast<double>(s.shutdown.leg_v[1]),
             static_cast<double>(s.shutdown.leg_v[2]));
  out.Printf("lv bus %s %.2f V | sensed load %.2f A",
             s.lv_bus_present ? "present" : "absent",
             static_cast<double>(s.lv_bus_v),
             static_cast<double>(s.load_current_a));
  out.Printf(
      "cooling %s | pumps %d | rad fans %d @ %d%% | batt fans %d/%d @ "
      "%d%%",
      ToString(s.cooling.state), s.cooling.pumps, s.cooling.rad_fans,
      Percent(s.cooling.rad_fan_speed), s.cooling.batt_fans1,
      s.cooling.batt_fans2, Percent(s.cooling.batt_fan_speed));
  out.Printf("can: vcu %d brake %d hvc %d pack %d inverter %d emeter %d",
             s.vcu_fresh, s.brake_pedal_fresh, s.hvc_fresh, s.hvc_pack_fresh,
             s.inverter_fresh, s.emeter_traffic);
  int faults = 0;
  for (size_t i = 0; i < kNumChannels; ++i) {
    if (IsFault(s.channels[i].state) || IsWarning(s.channels[i].state)) {
      out.Printf("  %s: %s", kChannelConfigs[i].name,
                 ToString(s.channels[i].state));
      ++faults;
    }
  }
  if (faults == 0) {
    out.Println("outputs: all healthy");
  }
}

void App::CmdChannels(void* self, longhorn::Console& out, const char*) {
  const Snapshot s = static_cast<App*>(self)->snapshot();
  out.Println(
      "name         req en state              current   output  "
      "retries override");
  for (size_t i = 0; i < kNumChannels; ++i) {
    const Snapshot::ChannelView& v = s.channels[i];
    char current[12] = "  n/a";
    char vout[12] = "  n/a";
    if (v.measured.has_current && v.measured.fault_asserted) {
      std::snprintf(current, sizeof(current), "FAULT");  // SNS at fault level
    } else if (v.measured.has_current) {
      std::snprintf(current, sizeof(current), "%5.2f A",
                    static_cast<double>(v.measured.current_a));
    }
    if (v.measured.has_vout) {
      std::snprintf(vout, sizeof(vout), "%5.1f V",
                    static_cast<double>(v.measured.vout_v));
    }
    out.Printf("%-12s %3d %2d %-18s %-9s %-7s %7u %s", kChannelConfigs[i].name,
               v.requested, v.enabled, ToString(v.state), current, vout,
               static_cast<unsigned>(v.retries), OverrideName(v.override_mode));
  }
}

void App::CmdSensors(void* self, longhorn::Console& out, const char*) {
  const Snapshot s = static_cast<App*>(self)->snapshot();
  out.Printf("bse 3: %.3f V %s, %.0f psi", static_cast<double>(s.bse_sensor_v),
             s.bse_valid ? "ok" : "OUT OF RANGE",
             static_cast<double>(s.bse_psi));
  if (s.loop_coolant.valid) {
    out.Printf("loop coolant: %.1f C (input %.2f V)",
               static_cast<double>(s.loop_coolant.c),
               static_cast<double>(s.loop_coolant_input_v));
  } else {
    out.Printf("loop coolant: %s (input %.2f V)",
               sensors::NtcFitted(cfg::kMotorLoopTempSensor) ? "invalid"
                                                             : "not fitted",
               static_cast<double>(s.loop_coolant_input_v));
  }
  if (s.ambient.valid) {
    out.Printf("ambient: %.1f C (input %.2f V)",
               static_cast<double>(s.ambient.c),
               static_cast<double>(s.ambient_input_v));
  } else {
    out.Printf(
        "ambient: %s (input %.2f V)",
        sensors::NtcFitted(cfg::kAmbientTempSensor) ? "invalid" : "not fitted",
        static_cast<double>(s.ambient_input_v));
  }
  out.Printf("mcu: %.1f C | vdda %.3f V", static_cast<double>(s.mcu.c),
             static_cast<double>(s.vdda_v));
  out.Printf("fans: rad %.0f rpm, batt1 %.0f rpm, batt2 %.0f rpm",
             static_cast<double>(s.fan_rpm[Index(TachId::kRadFans)]),
             static_cast<double>(s.fan_rpm[Index(TachId::kBattFans1)]),
             static_cast<double>(s.fan_rpm[Index(TachId::kBattFans2)]));
  out.Println("not readable on rev A: inverter temp, radiator temp, flow");
}

void App::CmdCooling(void* self, longhorn::Console& out, const char*) {
  const Snapshot s = static_cast<App*>(self)->snapshot();
  const CoolingInputs& in = s.cooling_in;
  const CoolingOutputs& c = s.cooling;
  out.Printf("state %s | drive %d", ToString(c.state), in.vehicle_drive);
  out.Printf(
      "loop: demand %d%%%s | coolant %s%.1f C, inverter coolant "
      "%s%.1f C, module %s%.1f C, motor %s%.1f C",
      Percent(c.loop_demand), c.loop_blind ? " (BLIND)" : "",
      in.loop_coolant.valid ? "" : "-", static_cast<double>(in.loop_coolant.c),
      in.inverter_coolant.valid ? "" : "-",
      static_cast<double>(in.inverter_coolant.c),
      in.inverter_module.valid ? "" : "-",
      static_cast<double>(in.inverter_module.c),
      in.motor_winding.valid ? "" : "-",
      static_cast<double>(in.motor_winding.c));
  out.Printf("battery: demand %d%%%s | hottest cell %s%.0f C",
             Percent(c.battery_demand), c.battery_blind ? " (BLIND)" : "",
             in.battery_cell_max.valid ? "" : "-",
             static_cast<double>(in.battery_cell_max.c));
  out.Printf(
      "pumps %d | rad fans %d @ %d%% (%s) | batt fans %d/%d @ %d%% "
      "(%s/%s)",
      c.pumps, c.rad_fans, Percent(c.rad_fan_speed),
      c.rad_fans_stalled ? "STALLED" : "ok", c.batt_fans1, c.batt_fans2,
      Percent(c.batt_fan_speed), c.batt_fans1_stalled ? "STALLED" : "ok",
      c.batt_fans2_stalled ? "STALLED" : "ok");
  out.Println("('-' = source unavailable)");
}

void App::CmdCan(void* self, longhorn::Console& out, const char*) {
  const Snapshot s = static_cast<App*>(self)->snapshot();
  out.Printf("critical: rx %lu (dropped %lu) tx %lu (dropped %lu) bus-offs %lu",
             static_cast<unsigned long>(s.critical_rx_frames),
             static_cast<unsigned long>(s.critical_rx_dropped),
             static_cast<unsigned long>(s.tx_sent),
             static_cast<unsigned long>(s.tx_dropped),
             static_cast<unsigned long>(s.critical_bus_offs));
  out.Printf("e-meter: rx %lu (dropped %lu) bus-offs %lu, %s",
             static_cast<unsigned long>(s.emeter_rx_frames),
             static_cast<unsigned long>(s.emeter_rx_dropped),
             static_cast<unsigned long>(s.emeter_bus_offs),
             s.emeter_traffic ? "traffic" : "silent");
  out.Printf("vcu state %s: prndl %u linelock %d",
             s.vcu_fresh ? "fresh" : "STALE",
             static_cast<unsigned>(s.vcu_state.prndl_state),
             s.vcu_state.line_lock_enabled);
  out.Printf("brake pedal %s: brake light %.0f%%",
             s.brake_pedal_fresh ? "fresh" : "STALE",
             static_cast<double>(s.brake_pedal.brake_light() * 100.0f));
  out.Printf("hvc indicators %s: imd %d bms %d",
             s.hvc_fresh ? "fresh" : "STALE", s.hvc_indicators.imd_error,
             s.hvc_indicators.bms_error);
  out.Printf("hvc pack %s: hottest cell %u C",
             s.hvc_pack_fresh ? "fresh" : "STALE",
             static_cast<unsigned>(s.hvc_pack.cell_top_temp));
  out.Printf("inverter %s: coolant %.1f C motor %.1f C module %.1f C",
             s.inverter_fresh ? "fresh" : "STALE",
             static_cast<double>(s.inverter_temps3.coolant_raw * 0.1f),
             static_cast<double>(s.inverter_temps3.motor_raw * 0.1f),
             static_cast<double>(s.inverter_temps1.hottest_module()));
}

bool App::SetOverride(const char* name, Override mode, longhorn::Console& out) {
  if (std::strcmp(name, "all") == 0) {
    // Every overridable output under one lock, so they all switch on the
    // same control tick (bench load tests). The rest are left alone.
    size_t count = 0;
    {
      ScopedLock lock(state_mutex_);
      for (size_t i = 0; i < kNumChannels; ++i) {
        if (kChannelConfigs[i].shell_override) {
          overrides_[i] = mode;
          ++count;
        }
      }
    }
    out.Printf("all -> %s (%u outputs)", OverrideName(mode),
               static_cast<unsigned>(count));
    for (size_t i = 0; i < kNumChannels; ++i) {
      if (!kChannelConfigs[i].shell_override) {
        out.Printf("%s can't be overridden", kChannelConfigs[i].name);
      }
    }
    return true;
  }
  for (size_t i = 0; i < kNumChannels; ++i) {
    if (std::strcmp(kChannelConfigs[i].name, name) != 0) {
      continue;
    }
    if (!kChannelConfigs[i].shell_override) {
      out.Printf("%s can't be overridden", name);
      return false;
    }
    {
      ScopedLock lock(state_mutex_);
      overrides_[i] = mode;
    }
    out.Printf("%s -> %s", name, OverrideName(mode));
    return true;
  }
  out.Printf("no output named '%s' (see /channels)", name);
  return false;
}

void App::CmdChannel(void* self, longhorn::Console& out, const char* args) {
  // "<name|all> <on|off|auto>"
  char name[24] = {};
  const char* space = std::strchr(args, ' ');
  const size_t name_len =
      space != nullptr ? static_cast<size_t>(space - args) : std::strlen(args);
  if (name_len == 0 || name_len >= sizeof(name) || space == nullptr) {
    out.Println("usage: /ch <name|all> on|off|auto");
    return;
  }
  std::memcpy(name, args, name_len);
  const char* mode = space + 1;
  while (*mode == ' ') {
    ++mode;
  }
  Override o;
  if (std::strcmp(mode, "on") == 0) {
    o = Override::kOn;
  } else if (std::strcmp(mode, "off") == 0) {
    o = Override::kOff;
  } else if (std::strcmp(mode, "auto") == 0) {
    o = Override::kAuto;
  } else {
    out.Println("usage: /ch <name|all> on|off|auto");
    return;
  }
  static_cast<App*>(self)->SetOverride(name, o, out);
}

void App::CmdClear(void* self, longhorn::Console& out, const char*) {
  auto* app = static_cast<App*>(self);
  {
    ScopedLock lock(app->state_mutex_);
    app->clear_latches_ = true;
  }
  out.Println("latched outputs re-armed");
}

void App::CmdDfu(void* self, longhorn::Console& out, const char*) {
  out.Println("rebooting into the USB DFU bootloader");
  static_cast<App*>(self)->dfu_requested_.store(true);
}

void App::CmdWatchdogTest(void* self, longhorn::Console& out, const char*) {
  // Bench check that the hardware really resets: everything keeps running,
  // the feeding just stops. After the reset, /status says so.
  out.Printf("not feeding the watchdog: expect a reset within %lu ms",
             static_cast<unsigned long>(cfg::kWatchdogTimeoutMs));
  static_cast<App*>(self)->starve_watchdog_.store(true);
}

}  // namespace pdu
