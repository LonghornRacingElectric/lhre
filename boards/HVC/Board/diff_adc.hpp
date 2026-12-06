#pragma once

#include "analog_sense.hpp"
#include "lhal/stm32/hal.hpp"

namespace hvc::board {

// hvc::SenseAdc on ADC2: TS (IN11+/IN12-) and current (IN3+/IN4-), both
// differential, converted alternately one at a time.
//
// Each conversion uses the ADC's hardware oversampler: 256 samples at
// the longest sample time (640.5 cycles), summed in hardware and shifted
// right by 4, so the result lands directly in the app's 1/16-count scale
// (256 x 12 bits >> 4 = 16 bits). That's ~4.6 ms of signal averaged per
// result while the CPU does nothing; the app then averages the last 8
// results per channel (CodeAverage), which together spans the ripple the
// bench showed on VREF+.
//
// Init() overrides CubeMX's ADC2 setup (oversampling off, rank 1 = IN3 at
// 2.5 cycles) at runtime instead of through the .ioc.
class StmSenseAdc final : public SenseAdc {
 public:
  explicit StmSenseAdc(ADC_HandleTypeDef* adc) : adc_(adc) {}

  // Enables oversampling, calibrates for differential mode, and starts
  // the first conversion. False on any HAL error.
  bool Init();
  bool Poll(SenseChannel* channel, int32_t* code_x16) override;

 private:
  bool Start(SenseChannel channel);

  ADC_HandleTypeDef* adc_;
  SenseChannel current_ = SenseChannel::kTs;
  bool running_ = false;  // a conversion was started and not yet read
};

}  // namespace hvc::board
