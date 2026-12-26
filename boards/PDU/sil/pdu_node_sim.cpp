// Host SIL wrapper for the real PDU application (pdu::App).
// Connects to the loopback TCP orchestrator with CAN, GPIO, and ADC fakes.

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>

#include "lhal/host/adc.hpp"
#include "lhal/host/can.hpp"
#include "lhal/host/gpio.hpp"
#include "lhal/host/pwm.hpp"
#include "lhal/host/uart.hpp"
#include "longhorn/led.hpp"
#include "pdu_app.hpp"
#include "pdu_config.hpp"
#include "pdu_fakes.hpp"
#include "pdu_io.hpp"
#include "tools/sil/node.hpp"

namespace {

using namespace pdu;

constexpr float kVdda = 3.3f;

// Adapts an LHAL host AdcScan bank to pdu::AnalogInputs so the SIL
// orchestrator can drive PDU analog channels through set_adc.
class SilAnalog final : public AnalogInputs {
 public:
  explicit SilAnalog(lhal::host::AdcScan* adc) : adc_(adc) {}

  float PinVolts(AnalogId id) override {
    const size_t ch = Index(id);
    if (ch >= adc_->channel_count()) {
      return 0.0f;
    }
    return static_cast<float>(adc_->Read(ch)) /
           static_cast<float>(adc_->full_scale()) * kVdda;
  }

  bool AnalogSupplyVolts(float* out) override {
    *out = kVdda;
    return true;
  }

  bool McuTemperatureC(float* out) override {
    *out = 30.0f;
    return true;
  }

 private:
  lhal::host::AdcScan* adc_;
};

void SetTap(lhal::host::AdcScan* adc, AnalogId id, float node_v) {
  adc->SetVolts(Index(id), node_v / cfg::kTapGain, kVdda);
}

void SetCurrent(lhal::host::AdcScan* adc, AnalogId id, float amps) {
  adc->SetVolts(Index(id), amps / cfg::kSenseAmpsPerVolt, kVdda);
}

void SetBseSensor(lhal::host::AdcScan* adc, float sensor_v) {
  adc->SetVolts(Index(AnalogId::kBrakePressure), sensor_v / cfg::kBseGain,
                kVdda);
}

}  // namespace

int main(int argc, char** argv) {
  lhre::sil::HostNode node("pdu");

  lhal::host::Can* critical_can = node.AddCan("Critical");
  lhal::host::Can* emeter_can = node.AddCan("Emeter");
  lhal::host::AdcScan* analog_adc = node.AddAdc("analog", kNumAnalog);
  SilAnalog analog(analog_adc);

  // Initialize shutdown taps to energized 24 V and BSE3 to 0 psi.
  // UpdatePlant() leaves these untouched so orchestrator set_adc calls stick.
  SetTap(analog_adc, AnalogId::kShutdown1, 24.0f);
  SetTap(analog_adc, AnalogId::kShutdown14, 24.0f);
  SetTap(analog_adc, AnalogId::kShutdown15, 24.0f);
  SetBseSensor(analog_adc, cfg::kBseZeroV);

  lhal::host::Gpio* en[kNumChannels] = {};
  lhal::host::Gpio* fault_n[kNumChannels] = {};
  for (size_t i = 0; i < kNumChannels; ++i) {
    const std::string base = kChannelConfigs[i].name;
    en[i] = node.AddGpioOutput(base + "_en", false);
    fault_n[i] = node.AddGpioInput(base + "_fault_n", true);
  }

  fakes::Tach tach;
  fakes::CanHealthFake critical_health;
  fakes::CanHealthFake emeter_health;
  lhal::host::Pwm rad_pwm;
  lhal::host::Pwm batt2_pwm;
  lhal::host::Pwm led_r;
  lhal::host::Pwm led_g;
  lhal::host::Pwm led_b;
  longhorn::RgbLed status_led(&led_r, &led_g, &led_b);
  lhal::host::Uart console;

  Peripherals p;
  p.clock = &node.clock();
  for (size_t i = 0; i < kNumChannels; ++i) {
    p.channel_enable[i] = en[i];
    p.channel_fault_n[i] = fault_n[i];
  }
  p.analog = &analog;
  p.tach = &tach;
  p.rad_fans_pwm = &rad_pwm;
  p.batt_fans2_pwm = &batt2_pwm;
  p.status_led = &status_led;
  p.critical_can = critical_can;
  p.critical_can_health = &critical_health;
  p.emeter_can = emeter_can;
  p.emeter_can_health = &emeter_health;
  p.console = &console;

  constexpr float kNominalLoadA[kNumChannels] = {
      3.0f, 4.0f, 2.5f, 1.2f, 1.2f, 1.5f, 0.3f, 0.3f, 0.4f, 0.0f,
  };
  float pulse_accum[kNumTach] = {};

  auto update_plant = [&]() {
    for (size_t i = 0; i < kNumChannels; ++i) {
      const ChannelConfig& cfg = kChannelConfigs[i];
      const bool on = en[i]->Read();
      const float supply =
          cfg.supply == ChannelSupply::kShutdown15 ? 10.0f : 24.0f;
      if (cfg.output_sense != AnalogId::kNone) {
        SetTap(analog_adc, cfg.output_sense, on ? supply : 0.0f);
      }
      if (cfg.current_sense != AnalogId::kNone) {
        SetCurrent(analog_adc, cfg.current_sense, on ? kNominalLoadA[i] : 0.0f);
      }
    }
    constexpr Channel kFanChannels[kNumTach] = {
        Channel::kRadFans,
        Channel::kBattFans1,
        Channel::kBattFans2,
    };
    const float fan_speeds[kNumTach] = {
        1.0f - rad_pwm.duty(),
        1.0f,
        1.0f - batt2_pwm.duty(),
    };
    for (size_t i = 0; i < kNumTach; ++i) {
      if (en[Index(kFanChannels[i])]->Read()) {
        pulse_accum[i] += 3000.0f * fan_speeds[i] * 2.0f / 60000.0f;
        while (pulse_accum[i] >= 1.0f) {
          pulse_accum[i] -= 1.0f;
          tach.AddPulses(static_cast<TachId>(i), 1);
        }
      }
    }
  };

  update_plant();
  auto app = std::make_unique<App>(p);
  return node.Run(argc, argv, [&](uint32_t /*now_ms*/) {
    update_plant();
    app->Step();
  });
}
