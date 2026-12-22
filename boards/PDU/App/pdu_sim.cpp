// Host simulation of the PDU: runs the app's real FreeRTOS tasks under the
// kernel's simulator port (real time) on a scripted car, and prints what
// the outputs and the CAN status do.
//
//   bazel run --config=local //boards/PDU:pdu_sim

#include <cstdio>

#include "FreeRTOS.h"
#include "lhal/host/can.hpp"
#include "lhal/host/gpio.hpp"
#include "lhal/host/pwm.hpp"
#include "lhal/host/system.hpp"
#include "pdu_app.hpp"
#include "pdu_can.hpp"
#include "pdu_fakes.hpp"
#include "task.h"

namespace {

using namespace pdu;

constexpr uint32_t kSimDurationMs = 11000;

struct SimWorld {
  lhal::host::SystemClock clock;
  lhal::host::Gpio en[kNumChannels];
  lhal::host::Gpio fault[kNumChannels];
  fakes::Analog analog;
  fakes::Tach tach;
  lhal::host::Pwm rad_pwm;
  lhal::host::Pwm batt2_pwm;
  lhal::host::CanNetwork bus;
  lhal::host::Can pdu_can{&bus};
  lhal::host::Can car{&bus};
  float pulse_accum[kNumTach] = {};
};

// The script: what the rest of the car is doing at time t.
struct Scene {
  bool hvc = false;
  bool imd_fault = false;
  bool inverter = false;
  float coolant_c = 30.0f;
  bool vcu = false;
  bool drive = false;
  bool linelock = false;
  float bse_psi = 0.0f;
  bool rad_fan_dead = false;
};

Scene SceneAt(uint32_t t) {
  Scene s;
  s.hvc = t >= 500;
  s.inverter = t >= 500;
  s.vcu = t >= 1000;
  s.drive = t >= 2000 && t < 8000;
  if (t >= 2500) {  // coolant climbs 30 → 58 °C over 3.5 s
    s.coolant_c = t >= 6000 ? 58.0f : 30.0f + 28.0f * (t - 2500) / 3500.0f;
  }
  s.bse_psi = (t >= 4000 && t < 4500) ? 150.0f : 0.0f;
  s.linelock = t >= 5000 && t < 6000;
  s.imd_fault = t >= 6500 && t < 7500;
  s.rad_fan_dead = t >= 8500;
  return s;
}

void Plant(SimWorld& w, const Scene& s) {
  for (size_t i = 0; i < kNumChannels; ++i) {
    const ChannelConfig& c = kChannelConfigs[i];
    const bool live = w.en[i].Read();
    const float supply = c.supply == ChannelSupply::kShutdown15 ? 10.0f : 24.0f;
    if (c.output_sense != AnalogId::kNone) {
      w.analog.SetTap(c.output_sense, live ? supply : 0.0f);
    }
    if (c.current_sense != AnalogId::kNone) {
      w.analog.SetCurrent(c.current_sense, live ? 1.0f : 0.0f);
    }
  }
  w.analog.SetTap(AnalogId::kShutdown1, 24.0f);
  w.analog.SetTap(AnalogId::kShutdown14, 24.0f);
  w.analog.SetTap(AnalogId::kShutdown15, 24.0f);
  w.analog.SetBsePsi(s.bse_psi);

  const float rad_speed = 1.0f - w.rad_pwm.duty();
  if (w.en[Index(Channel::kRadFans)].Read() && !s.rad_fan_dead) {
    w.pulse_accum[0] += 3000.0f * rad_speed * 2.0f / 60000.0f * 2.0f;
    while (w.pulse_accum[0] >= 1.0f) {
      w.pulse_accum[0] -= 1.0f;
      w.tach.AddPulses(TachId::kRadFans, 1);
    }
  }
}

void SendTraffic(SimWorld& w, const Scene& s) {
  if (s.vcu) {
    can::VcuState vcu;
    vcu.prndl_state = s.drive ? can::VcuState::kDrive : can::VcuState::kPark;
    vcu.line_lock_enabled = s.linelock;
    w.car.Send(vcu.ToFrame());
  }
  if (s.hvc) {
    can::HvcIndicators ind;
    ind.imd_error = s.imd_fault;
    w.car.Send(ind.ToFrame());
    can::HvcPackStatus pack;
    pack.cell_top_temp = 28;
    w.car.Send(pack.ToFrame());
  }
  if (s.inverter) {
    can::InverterTemps3 t3;
    t3.coolant_raw = can::wire::ToI16(s.coolant_c, 0.1f);
    t3.motor_raw = can::wire::ToI16(40.0f, 0.1f);
    w.car.Send(t3.ToFrame());
    can::InverterTemps1 t1;
    t1.module_a_raw = can::wire::ToI16(35.0f, 0.1f);
    w.car.Send(t1.ToFrame());
  }
}

// Plays the car: script, plant, traffic; prints output changes and a
// once-a-second status line decoded from the PDU's own broadcasts.
void CarTaskLoop(void* arg) {
  SimWorld& w = *static_cast<SimWorld*>(arg);
  bool last_on[kNumChannels] = {};
  uint32_t last_print = 0;
  can::PduStatus status;
  can::PduCooling cooling;
  while (w.clock.Millis() < kSimDurationMs) {
    const uint32_t t = w.clock.Millis();
    const Scene scene = SceneAt(t);
    Plant(w, scene);
    if (t % 10 < 2) {
      SendTraffic(w, scene);
    }

    for (size_t i = 0; i < kNumChannels; ++i) {
      const bool on = w.en[i].Read();
      if (on != last_on[i]) {
        std::printf("[%5u ms] %-11s %s\n", t, kChannelConfigs[i].name,
                    on ? "ON" : "off");
      }
      last_on[i] = on;
    }

    lhal::CanFrame f;
    while (w.car.Receive(&f)) {
      if (can::PduStatus::Matches(f.id)) {
        status = can::PduStatus::FromFrame(f);
      } else if (can::PduCooling::Matches(f.id)) {
        cooling = can::PduCooling::FromFrame(f);
      }
    }
    if (t - last_print >= 1000) {
      last_print = t;
      std::printf(
          "[%5u ms] status: vehicle %s, tssi %s, cooling %s, rad fans "
          "%u%%%s, faults 0x%03x\n",
          t, ToString(static_cast<VehicleMode>(status.vehicle_mode)),
          ToString(static_cast<TssiState>(status.tssi_state)),
          ToString(static_cast<CoolingState>(cooling.state)),
          static_cast<unsigned>(cooling.rad_fan_speed_pct),
          (cooling.flags & can::PduCooling::kRadFansStalled) ? " STALLED" : "",
          static_cast<unsigned>(status.fault_bits));
    }
    vTaskDelay(pdMS_TO_TICKS(2));
  }
  vTaskEndScheduler();
}

}  // namespace

int main() {
  static SimWorld world;
  for (lhal::host::Gpio& f : world.fault) {
    f.Write(true);
  }
  Plant(world, SceneAt(0));

  Peripherals p;
  p.clock = &world.clock;
  for (size_t i = 0; i < kNumChannels; ++i) {
    p.channel_enable[i] = &world.en[i];
    p.channel_fault_n[i] = &world.fault[i];
  }
  p.analog = &world.analog;
  p.tach = &world.tach;
  p.rad_fans_pwm = &world.rad_pwm;
  p.batt_fans2_pwm = &world.batt2_pwm;
  p.critical_can = &world.pdu_can;
  static App app(p);

  std::printf("PDU sim: scripted drive for %u ms...\n", kSimDurationMs);
  app.StartTasks();

  static StaticTask_t car_tcb;
  static StackType_t car_stack[configMINIMAL_STACK_SIZE];
  xTaskCreateStatic(CarTaskLoop, "car", configMINIMAL_STACK_SIZE, &world,
                    tskIDLE_PRIORITY + 2, car_stack, &car_tcb);

  vTaskStartScheduler();  // returns when the car task ends the sim

  const Snapshot s = app.snapshot();
  std::printf("PDU sim: done (%lu frames sent, cooling %s)\n",
              static_cast<unsigned long>(s.tx_sent), ToString(s.cooling.state));
  return 0;
}
