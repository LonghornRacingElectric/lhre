#include "stm32_analog.hpp"

#include "adc.h"
#include "main.h"

namespace pdu::board {
namespace {

// DMA targets, one per ADC, in the rank order MX_ADCx_Init() programs
// (PDU.ioc). Moving a rank in CubeMX means updating kSources to match.
volatile uint16_t g_adc1[9];  // 7 pins, then VREFINT, then the temp sensor
volatile uint16_t g_adc2[5];
volatile uint16_t g_adc3[6];
volatile uint16_t g_adc4[1];
volatile uint16_t g_adc5[2];
constexpr size_t kAdc1Vrefint = 7;
constexpr size_t kAdc1TempSensor = 8;

struct Source {
  volatile uint16_t* buffer;
  size_t rank;  // zero-based
};

// Indexed by AnalogId.
const Source kSources[] = {
    {g_adc3, 2},  // kPumpsCurrent       PD14  ADC3_IN11
    {g_adc2, 4},  // kRadFansCurrent     PB15  ADC2_IN15
    {g_adc3, 0},  // kBattFans1Current   PB13  ADC3_IN5
    {g_adc3, 1},  // kBattFans2Current   PD13  ADC3_IN10
    {g_adc5, 0},  // kTssiGreenCurrent   PA8   ADC5_IN1
    {g_adc1, 0},  // kBrakeLightCurrent  PA3   ADC1_IN4
    {g_adc2, 0},  // kSpareCurrent       PC5   ADC2_IN11
    {g_adc1, 2},  // kBoardsVout         PC3   ADC1_IN9
    {g_adc1, 3},  // kRadFansVout        PB14  ADC1_IN5
    {g_adc1, 1},  // kBattFans1Vout      PB11  ADC1_IN14
    {g_adc3, 3},  // kBattFans2Vout      PD11  ADC3_IN8
    {g_adc1, 5},  // kTssiRedVout        PC0   ADC1_IN6
    {g_adc5, 1},  // kTssiGreenVout      PA9   ADC5_IN2
    {g_adc2, 1},  // kBrakeLightVout     PA7   ADC2_IN4
    {g_adc1, 4},  // kSpareVout          PB0   ADC1_IN15
    {g_adc2, 2},  // kShutdown1          PB2   ADC2_IN12
    {g_adc1, 6},  // kShutdown14         PB1   ADC1_IN12
    {g_adc2, 3},  // kShutdown15         PA6   ADC2_IN3
    {g_adc4, 0},  // kBrakePressure      PE15  ADC4_IN2
    {g_adc3, 4},  // kMotorLoopTemp      PE10  ADC3_IN14
    {g_adc3, 5},  // kAmbientTemp        PE12  ADC3_IN16
};
static_assert(sizeof(kSources) / sizeof(kSources[0]) == kNumAnalog,
              "one source per AnalogId");

constexpr float kFullScale = 4095.0f;  // 12-bit
constexpr float kNominalVdda = 3.3f;

// VDDA from VREFINT against its factory calibration (taken at VDDA = 3.0 V).
// Falls back to nominal before the first scan lands or on a wild value.
bool MeasureVdda(float* out) {
  const uint16_t raw = g_adc1[kAdc1Vrefint];
  if (raw == 0) {
    return false;
  }
  const float vdda = static_cast<float>(VREFINT_CAL_VREF) * 1e-3f *
                     static_cast<float>(*VREFINT_CAL_ADDR) /
                     static_cast<float>(raw);
  if (vdda < 2.9f || vdda > 3.6f) {
    return false;
  }
  *out = vdda;
  return true;
}

float Vdda() {
  float vdda = kNominalVdda;
  MeasureVdda(&vdda);
  return vdda;
}

struct Converter {
  ADC_HandleTypeDef* adc;
  volatile uint16_t* buffer;
  uint32_t length;
  IRQn_Type dma_irq;
};
const Converter kConverters[] = {
    {&hadc1, g_adc1, sizeof(g_adc1) / sizeof(g_adc1[0]), DMA1_Channel1_IRQn},
    {&hadc2, g_adc2, sizeof(g_adc2) / sizeof(g_adc2[0]), DMA1_Channel2_IRQn},
    {&hadc3, g_adc3, sizeof(g_adc3) / sizeof(g_adc3[0]), DMA1_Channel3_IRQn},
    {&hadc4, g_adc4, sizeof(g_adc4) / sizeof(g_adc4[0]), DMA1_Channel4_IRQn},
    {&hadc5, g_adc5, sizeof(g_adc5) / sizeof(g_adc5[0]), DMA1_Channel5_IRQn},
};

// Starts a scan from rank 0 into buffer[0], so ranks and slots line up.
bool StartScan(const Converter& c) {
  if (HAL_ADC_Start_DMA(
          c.adc, reinterpret_cast<uint32_t*>(const_cast<uint16_t*>(c.buffer)),
          c.length) != HAL_OK) {
    return false;
  }
  // The DMA wraps forever on its own; its half/full-transfer interrupts
  // would only cost CPU (thousands per second across five ADCs).
  HAL_NVIC_DisableIRQ(c.dma_irq);
  return true;
}

}  // namespace

bool Stm32Analog::Start() {
  for (const Converter& c : kConverters) {
    if (HAL_ADCEx_Calibration_Start(c.adc, ADC_SINGLE_ENDED) != HAL_OK) {
      return false;
    }
  }
  for (const Converter& c : kConverters) {
    if (!StartScan(c)) {
      return false;
    }
  }
  return true;
}

void Stm32Analog::Service() {
  for (const Converter& c : kConverters) {
    // On an overrun the ADC stops issuing DMA requests until OVR clears, and
    // clearing it alone would resume mid-scan with every rank shifted. A
    // restart realigns the scan; the calibration survives (the ADC's
    // regulator stays on).
    if (__HAL_ADC_GET_FLAG(c.adc, ADC_FLAG_OVR)) {
      HAL_ADC_Stop_DMA(c.adc);
      StartScan(c);
    }
  }
}

float Stm32Analog::PinVolts(AnalogId id) {
  const size_t i = Index(id);
  if (i >= kNumAnalog) {
    return 0.0f;
  }
  const Source& s = kSources[i];
  return static_cast<float>(s.buffer[s.rank]) * Vdda() / kFullScale;
}

bool Stm32Analog::AnalogSupplyVolts(float* out) { return MeasureVdda(out); }

bool Stm32Analog::McuTemperatureC(float* out) {
  const uint16_t raw = g_adc1[kAdc1TempSensor];
  if (raw == 0) {
    return false;
  }
  // The two calibration points were taken at VDDA = 3.0 V: rescale the
  // reading to that reference, then interpolate.
  const float at_cal_ref = static_cast<float>(raw) * Vdda() * 1000.0f /
                           static_cast<float>(TEMPSENSOR_CAL_VREFANALOG);
  const float cal1 = static_cast<float>(*TEMPSENSOR_CAL1_ADDR);
  const float cal2 = static_cast<float>(*TEMPSENSOR_CAL2_ADDR);
  if (cal2 <= cal1) {
    return false;
  }
  constexpr float kT1 = static_cast<float>(TEMPSENSOR_CAL1_TEMP);
  constexpr float kT2 = static_cast<float>(TEMPSENSOR_CAL2_TEMP);
  *out = (at_cal_ref - cal1) * (kT2 - kT1) / (cal2 - cal1) + kT1;
  return true;
}

}  // namespace pdu::board
