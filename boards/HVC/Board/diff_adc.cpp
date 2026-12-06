#include "diff_adc.hpp"

namespace hvc::board {
namespace {

uint32_t AdcChannel(SenseChannel channel) {
  // The negative input of a differential channel is the next one up.
  return channel == SenseChannel::kTs ? ADC_CHANNEL_11 : ADC_CHANNEL_3;
}

SenseChannel Other(SenseChannel channel) {
  return channel == SenseChannel::kTs ? SenseChannel::kCurrent
                                      : SenseChannel::kTs;
}

}  // namespace

bool StmSenseAdc::Init() {
  // Re-init with the oversampler on. HAL_ADC_Init only touches what's
  // safe while the ADC is disabled, which it still is after MX_ADC2_Init.
  adc_->Init.OversamplingMode = ENABLE;
  adc_->Init.Oversampling.Ratio = ADC_OVERSAMPLING_RATIO_256;
  adc_->Init.Oversampling.RightBitShift = ADC_RIGHTBITSHIFT_4;
  adc_->Init.Oversampling.TriggeredMode = ADC_TRIGGEREDMODE_SINGLE_TRIGGER;
  adc_->Init.Oversampling.OversamplingStopReset =
      ADC_REGOVERSAMPLING_CONTINUED_MODE;
  if (HAL_ADC_Init(adc_) != HAL_OK) {
    return false;
  }
  // Differential mode has its own calibration factor; run it before the
  // ADC is first enabled. It survives the disable/enable between
  // conversions.
  if (HAL_ADCEx_Calibration_Start(adc_, ADC_DIFFERENTIAL_ENDED) != HAL_OK) {
    return false;
  }
  return Start(SenseChannel::kTs);
}

bool StmSenseAdc::Start(SenseChannel channel) {
  // The single-ended/differential selection can only change while the
  // ADC is disabled, and HAL_ADC_Stop disables it, so stop first.
  HAL_ADC_Stop(adc_);
  ADC_ChannelConfTypeDef config = {};
  config.Channel = AdcChannel(channel);
  config.Rank = ADC_REGULAR_RANK_1;
  config.SamplingTime = ADC_SAMPLETIME_640CYCLES_5;
  config.SingleDiff = ADC_DIFFERENTIAL_ENDED;
  config.OffsetNumber = ADC_OFFSET_NONE;
  running_ = HAL_ADC_ConfigChannel(adc_, &config) == HAL_OK &&
             HAL_ADC_Start(adc_) == HAL_OK;
  current_ = channel;
  return running_;
}

bool StmSenseAdc::Poll(SenseChannel* channel, int32_t* code_x16) {
  if (!running_) {
    // A start failed earlier; retry the same channel.
    Start(current_);
    return false;
  }
  // EOC rises once all 256 oversampled conversions are summed.
  if (__HAL_ADC_GET_FLAG(adc_, ADC_FLAG_EOC) == 0) {
    return false;
  }
  *channel = current_;
  *code_x16 = static_cast<int32_t>(HAL_ADC_GetValue(adc_));
  Start(Other(current_));
  return true;
}

}  // namespace hvc::board
