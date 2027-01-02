// PDU firmware entry point — hand-written, not CubeMX-generated. Everything
// under Core/ is CubeMX-owned and safe to regenerate; everything under
// Board/ is ours and CubeMX never touches it.
//
// Bring-up happens here at the ST HAL level (the MX_*_Init() functions from
// Core/, plus what CubeMX can't express: ADC calibration, CAN filters,
// transceiver enables), then the peripherals are wrapped in LHAL adapters
// and the Board/ backends and handed to the application in App/, which is
// LHAL-only and also runs on the host (:pdu_app_test, :pdu_sim).

#include "main.h"

#include "FreeRTOS.h"
#include "adc.h"
#include "console.hpp"
#include "dma.h"
#include "fdcan.h"
#include "gpio.h"
#include "lhal/stm32/can.hpp"
#include "lhal/stm32/gpio.hpp"
#include "lhal/stm32/init.hpp"  // SystemClock_Config(), from Core/Src/main.c
#include "lhal/stm32/pwm.hpp"
#include "lhal/stm32/system.hpp"
#include "lhal/stm32/uart.hpp"
#include "lhal/stm32/usb_cdc.hpp"
#include "longhorn/led.hpp"
#include "pdu_app.hpp"
#include "pdu_can.hpp"
#include "stm32_analog.hpp"
#include "stm32_can_health.hpp"
#include "stm32_tach.hpp"
#include "stm32_watchdog.hpp"
#include "task.h"
#include "tim.h"
#include "usart.h"
#include "usb_device.h"

extern "C" {
extern USBD_HandleTypeDef hUsbDeviceFS;  // USB_Device/App/usb_device.c
}

namespace {

using pdu::kNumChannels;

// Scales every duty written to one status-LED colour, so the RgbLed's
// rainbow and solid colours come out balanced and dimmed for this board's
// resistors (kStatusLed*Scale in pdu_config.hpp).
class ScaledPwm final : public lhal::Pwm {
 public:
  ScaledPwm(lhal::Pwm* pwm, float scale) : pwm_(pwm), scale_(scale) {}

  void SetDuty(float duty) override { pwm_->SetDuty(duty * scale_); }

 private:
  lhal::Pwm* pwm_;
  float scale_;
};

// Only what App decodes reaches FDCAN1's 3-deep RX FIFO: two IDs per
// dual-ID filter element (StdFiltersNbr = 8 in PDU.ioc), everything else
// rejected in hardware.
void ConfigureCriticalFilters(FDCAN_HandleTypeDef* fdcan) {
  static_assert((pdu::can::kNumCriticalRxIds + 1) / 2 <= 8,
                "more IDs than FDCAN1 filter elements (PDU.ioc)");
  FDCAN_FilterTypeDef filter = {};
  filter.IdType = FDCAN_STANDARD_ID;
  filter.FilterType = FDCAN_FILTER_DUAL;
  filter.FilterConfig = FDCAN_FILTER_TO_RXFIFO0;
  for (size_t i = 0; i < pdu::can::kNumCriticalRxIds; i += 2) {
    filter.FilterIndex = static_cast<uint32_t>(i / 2);
    filter.FilterID1 = pdu::can::kCriticalRxIds[i];
    filter.FilterID2 = i + 1 < pdu::can::kNumCriticalRxIds
                           ? pdu::can::kCriticalRxIds[i + 1]
                           : pdu::can::kCriticalRxIds[i];
    if (HAL_FDCAN_ConfigFilter(fdcan, &filter) != HAL_OK) {
      Error_Handler();
    }
  }
  if (HAL_FDCAN_ConfigGlobalFilter(fdcan, FDCAN_REJECT, FDCAN_REJECT,
                                   FDCAN_REJECT_REMOTE,
                                   FDCAN_REJECT_REMOTE) != HAL_OK) {
    Error_Handler();
  }
}

// The energy-meter bus is listened to whole (its protocol isn't decoded
// yet). FDCAN2 runs in bus-monitoring mode (PDU.ioc): it never transmits,
// acknowledges, or sends error frames on a bus it doesn't own.
void ConfigureEmeterFilters(FDCAN_HandleTypeDef* fdcan) {
  if (HAL_FDCAN_ConfigGlobalFilter(
          fdcan, FDCAN_ACCEPT_IN_RX_FIFO0, FDCAN_ACCEPT_IN_RX_FIFO0,
          FDCAN_REJECT_REMOTE, FDCAN_REJECT_REMOTE) != HAL_OK) {
    Error_Handler();
  }
}

#ifdef ENABLE_DFU
// BOOT0 = (BOOT0 switch) OR (BOOT0_TRIG through 47k into 100n). Charge the
// RC (τ ≈ 4.7 ms), then reset: the capacitor holds BOOT0 high through the
// reset, so the ST system bootloader (USB DFU) starts, and it has drained
// long before the next boot. All outputs drop while flashing.
void EnterBootloader(void* /*context*/) {
  HAL_GPIO_WritePin(BOOT0_TRIG_GPIO_Port, BOOT0_TRIG_Pin, GPIO_PIN_SET);
  const uint32_t start = HAL_GetTick();
  while (HAL_GetTick() - start < 50) {
  }
  NVIC_SystemReset();
}
#endif

}  // namespace

int main() {
  HAL_Init();
  // Outputs first: MX_GPIO_Init() drives every EN pin to its PDU.ioc
  // default — BOARDS_EN high, the rest low, both CAN transceivers in
  // standby — before the slow HSE/PLL start-up, so the control boards have
  // power within microseconds of reset. (lhal::stm32::InitCore() would run
  // the clock config first.)
  MX_GPIO_Init();
  const bool reset_by_watchdog = pdu::board::Stm32Watchdog::TakeResetFlag();
  SystemClock_Config();
  MX_DMA_Init();
  MX_ADC1_Init();
  MX_ADC2_Init();
  MX_ADC3_Init();
  MX_ADC4_Init();
  MX_ADC5_Init();
  MX_FDCAN1_Init();
  MX_FDCAN2_Init();
  MX_TIM2_Init();
  MX_TIM5_Init();
  MX_USART3_UART_Init();
  // 8-deep RX FIFO: headroom for typing between shell polls.
  HAL_UARTEx_EnableFifoMode(&huart3);

  // Everything the tasks touch must be static: the Cortex-M port reclaims
  // main()'s stack for interrupts when the scheduler starts.
  static lhal::stm32::Clock clock;

  // In pdu::Channel order.
  static lhal::stm32::Gpio enable[kNumChannels] = {
      {BOARDS_EN_GPIO_Port, BOARDS_EN_Pin},
      {PUMPS_EN_GPIO_Port, PUMPS_EN_Pin},
      {RAD_FANS_EN_GPIO_Port, RAD_FANS_EN_Pin},
      {BATT_FANS1_EN_GPIO_Port, BATT_FANS1_EN_Pin},
      {BATT_FANS2_EN_GPIO_Port, BATT_FANS2_EN_Pin},
      {LINELOCK_EN_GPIO_Port, LINELOCK_EN_Pin},
      {TSSI_RED_EN_GPIO_Port, TSSI_RED_EN_Pin},
      {TSSI_GREEN_EN_GPIO_Port, TSSI_GREEN_EN_Pin},
      {BRAKE_LIGHT_EN_GPIO_Port, BRAKE_LIGHT_EN_Pin},
      {SPARE_EN_GPIO_Port, SPARE_EN_Pin},
  };
  static lhal::stm32::Gpio fault_n[kNumChannels] = {
      {BOARDS_FAULT_GPIO_Port, BOARDS_FAULT_Pin},
      {PUMPS_FAULT_GPIO_Port, PUMPS_FAULT_Pin},
      {RAD_FANS_FAULT_GPIO_Port, RAD_FANS_FAULT_Pin},
      {BATT_FANS1_FAULT_GPIO_Port, BATT_FANS1_FAULT_Pin},
      {BATT_FANS2_FAULT_GPIO_Port, BATT_FANS2_FAULT_Pin},
      {LINELOCK_FAULT_GPIO_Port, LINELOCK_FAULT_Pin},
      {TSSI_RED_FAULT_GPIO_Port, TSSI_RED_FAULT_Pin},
      {TSSI_GREEN_FAULT_GPIO_Port, TSSI_GREEN_FAULT_Pin},
      {BRAKE_LIGHT_FAULT_GPIO_Port, BRAKE_LIGHT_FAULT_Pin},
      {SPARE_FAULT_GPIO_Port, SPARE_FAULT_Pin},
  };

  static pdu::board::Stm32Analog analog;
  if (!analog.Start()) {
    Error_Handler();
  }
  static pdu::board::Stm32Tach tach;

  // Fan PWM lines (TIM5, 25 kHz). Duty 0 leaves each NMOS off.
  static lhal::stm32::Pwm batt_fans2_pwm(&htim5, TIM_CHANNEL_3);
  static lhal::stm32::Pwm rad_fans_pwm(&htim5, TIM_CHANNEL_4);
  batt_fans2_pwm.Start();
  rad_fans_pwm.Start();

  // Status LED (TIM2, 1 kHz): common anode on 3.3 V, so each colour lights
  // while its pin is low, and PDU.ioc makes the outputs active-low to keep
  // duty = brightness. PA0 green, PA1 red, PA2 blue.
  static lhal::stm32::Pwm led_r(&htim2, TIM_CHANNEL_2);
  static lhal::stm32::Pwm led_g(&htim2, TIM_CHANNEL_1);
  static lhal::stm32::Pwm led_b(&htim2, TIM_CHANNEL_3);
  led_r.Start();
  led_g.Start();
  led_b.Start();
  static ScaledPwm led_r_scaled(&led_r, pdu::cfg::kStatusLedRedScale);
  static ScaledPwm led_g_scaled(&led_g, pdu::cfg::kStatusLedGreenScale);
  static ScaledPwm led_b_scaled(&led_b, pdu::cfg::kStatusLedBlueScale);
  static longhorn::RgbLed status_led(&led_r_scaled, &led_g_scaled,
                                     &led_b_scaled);

  // Console: the board's own USB port and the ST-LINK VCP on the debug
  // header (USART3, 115200 8N1), teed.
  static lhal::stm32::UsbCdc usb(&hUsbDeviceFS);  // before MX_USB_Device_Init
  MX_USB_Device_Init();
  static lhal::stm32::Uart debug_uart(&huart3);
  static pdu::TeeUart console(&usb, &debug_uart);

  static lhal::stm32::Can critical_can(&hfdcan1);
  static lhal::stm32::Can emeter_can(&hfdcan2);
  static pdu::board::FdcanHealth critical_health(&critical_can);
  static pdu::board::FdcanHealth emeter_health(&emeter_can);
  ConfigureCriticalFilters(&hfdcan1);
  ConfigureEmeterFilters(&hfdcan2);

  pdu::Peripherals p;
  p.clock = &clock;
  for (size_t i = 0; i < kNumChannels; ++i) {
    p.channel_enable[i] = &enable[i];
    p.channel_fault_n[i] = &fault_n[i];
  }
  p.analog = &analog;
  p.tach = &tach;
  p.rad_fans_pwm = &rad_fans_pwm;
  p.batt_fans2_pwm = &batt_fans2_pwm;
  p.status_led = &status_led;
  p.critical_can = &critical_can;
  p.critical_can_health = &critical_health;
  p.emeter_can = &emeter_can;
  p.emeter_can_health = &emeter_health;
  p.console = &console;
#ifdef ENABLE_DFU
  p.enter_bootloader = &EnterBootloader;
#endif
  p.feed_watchdog = &pdu::board::Stm32Watchdog::Feed;
  p.reset_by_watchdog = reset_by_watchdog;

  // The app installs its CAN receive callbacks in its constructor, so the
  // controllers start only after it exists: with no callback, LHAL leaves
  // frames in the 3-deep hardware FIFO, and a full FIFO raises no further
  // receive interrupts.
  static pdu::App app(p);

  if (!lhal::IsOk(critical_can.Start()) || !lhal::IsOk(emeter_can.Start())) {
    Error_Handler();
  }
  // TJA1462: STB low = normal mode.
  HAL_GPIO_WritePin(CRITICAL_CAN_STB_GPIO_Port, CRITICAL_CAN_STB_Pin,
                    GPIO_PIN_RESET);
  HAL_GPIO_WritePin(EMETER_CAN_STB_GPIO_Port, EMETER_CAN_STB_Pin,
                    GPIO_PIN_RESET);

  app.StartTasks();
  // Last, so bring-up never has to feed it: the control task, which runs
  // first and at the highest priority, feeds it within a tick.
  pdu::board::Stm32Watchdog::Start(pdu::cfg::kWatchdogTimeoutMs);
  vTaskStartScheduler();

  Error_Handler();  // the scheduler only returns if it failed to start
}

// configCHECK_FOR_STACK_OVERFLOW = 2 (PDU.ioc). A task overran its stack and
// nothing downstream can be trusted: stop where a debugger can see it. With
// no debugger halting the core, the watchdog resets the MCU within
// kWatchdogTimeoutMs (and so does any other hang, a HardFault included).
extern "C" void vApplicationStackOverflowHook(TaskHandle_t /*task*/,
                                              char* /*task_name*/) {
  Error_Handler();
}

// Error_Handler() and assert_failed() come from the CubeMX-generated
// Core/Src/main.c; customize them there inside USER CODE sections.
