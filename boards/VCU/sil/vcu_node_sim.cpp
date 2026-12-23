// Host SIL wrapper for the real VCU vehicle app (vcu::App).
// Connects to the loopback TCP orchestrator with CAN, GPIO, ADC, and TestClock
// exposed over LHAL host fakes.

#include <cstdint>
#include <memory>

#include "app/vcu_app.hpp"
#include "config/params.hpp"
#include "io/peripherals.hpp"
#include "lhal/host/dac.hpp"
#include "lhal/host/pwm.hpp"
#include "lhal/host/uart.hpp"
#include "lhal/host/watchdog.hpp"
#include "tools/sil/node.hpp"

namespace {

constexpr uint16_t kVrefintCal = 1650;   // counts at 3.0 V
constexpr uint16_t kVrefintAt33 = 1500;  // 3.0 * 1650 / 1500 = 3.3 V
constexpr float kVdda = 3.3f;

class FakeBoard final : public vcu::BoardServices {
 public:
  void EnterBootloader() override {}
  uint32_t LoadFaultLatch() override { return stored_; }
  void SaveFaultLatch(uint32_t value) override { stored_ = value; }

 private:
  uint32_t stored_ = 0;
};

void SetSensorVolts(lhal::host::AdcScan* adc, size_t channel, float source_v,
                    float divider_ratio) {
  adc->SetVolts(channel, source_v * divider_ratio, kVdda);
}

}  // namespace

int main(int argc, char** argv) {
  lhre::sil::HostNode node("vcu");
  const vcu::Params& params = vcu::ParamsFor(vcu::kDefaultEventMode);

  lhal::host::Can* critical_can = node.AddCan("Critical");
  lhal::host::Can* data_can = node.AddCan("Data Acq");
  lhal::host::AdcScan* adc1 = node.AddAdc("adc1", vcu::kAdc1Channels);
  lhal::host::AdcScan* adc2 = node.AddAdc("adc2", vcu::kAdc2Channels);

  adc1->Set(vcu::kAdc1Vrefint, kVrefintAt33);
  const float sensor_r = params.analog.sensor_divider_ratio;
  const float shutdown_r = params.analog.shutdown_divider_ratio;
  SetSensorVolts(adc1, vcu::kAdc1Apps1, 0.5f, sensor_r);
  SetSensorVolts(adc1, vcu::kAdc1Apps2, 0.5f, sensor_r);
  SetSensorVolts(adc1, vcu::kAdc1Bse1, 0.5f, sensor_r);
  SetSensorVolts(adc1, vcu::kAdc1Bse2, 0.5f, sensor_r);
  SetSensorVolts(adc1, vcu::kAdc1ShutdownOut, 24.0f, shutdown_r);
  SetSensorVolts(adc2, vcu::kAdc2Steering, 2.5f, sensor_r);
  SetSensorVolts(adc2, vcu::kAdc2ShutdownIn, 24.0f, shutdown_r);

  lhal::host::Uart vcp;
  lhal::host::Uart usb;
  lhal::host::WaveformDac dac;
  lhal::host::Watchdog watchdog;
  lhal::host::Pwm led_r;
  lhal::host::Pwm led_g;
  lhal::host::Pwm led_b;
  longhorn::RgbLed status_led(&led_r, &led_g, &led_b);
  FakeBoard board;

  vcu::Peripherals p;
  p.clock = &node.clock();
  p.critical_can = critical_can;
  p.data_can = data_can;
  p.debug_uart = &vcp;
  p.usb_uart = &usb;
  p.adc1 = adc1;
  p.adc2 = adc2;
  p.audio_dac = &dac;
  p.watchdog = &watchdog;
  p.led_r = &led_r;
  p.led_g = &led_g;
  p.led_b = &led_b;
  p.status_led = &status_led;
  p.inputs = {
      node.AddGpioInput("b1_disconnect"),
      node.AddGpioInput("b1_overvoltage"),
      node.AddGpioInput("b2_disconnect"),
      node.AddGpioInput("b2_overvoltage"),
      node.AddGpioInput("hard_braking"),
      node.AddGpioInput("combined_condition"),
      node.AddGpioInput("fault_confirmed"),
      node.AddGpioInput("latch_state"),
      node.AddGpioInput("linelock_out"),
      node.AddGpioInput("motor_power"),
      node.AddGpioInput("motor_disconnect"),
      node.AddGpioInput("rtd_switch", true),  // pull-up: released
  };
  p.outputs = {
      node.AddGpioOutput("linelock_ctrl"),
      node.AddGpioOutput("amp_shutdown"),
      node.AddGpioOutput("bms_error_led", true),
      node.AddGpioOutput("imd_error_led", true),
      node.AddGpioOutput("crit_stb"),
      node.AddGpioOutput("data_stb"),
  };
  p.board = &board;
  p.reset_cause = lhal::ResetCause::kPowerOn;
  p.vrefint_cal = kVrefintCal;

  // Heap-allocate vcu::App because its static FreeRTOS task stacks exceed 1 MB.
  auto app = std::make_unique<vcu::App>(p);
  return node.Run(argc, argv, [&](uint32_t /*now_ms*/) { app->Step(); });
}
