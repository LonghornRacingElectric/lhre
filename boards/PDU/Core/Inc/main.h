/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.h
  * @brief          : Header for main.c file.
  *                   This file contains the common defines of the application.
  ******************************************************************************
  * @attention
  *
  * Copyright (c) 2026 STMicroelectronics.
  * All rights reserved.
  *
  * This software is licensed under terms that can be found in the LICENSE file
  * in the root directory of this software component.
  * If no LICENSE file comes with this software, it is provided AS-IS.
  *
  ******************************************************************************
  */
/* USER CODE END Header */

/* Define to prevent recursive inclusion -------------------------------------*/
#ifndef __MAIN_H
#define __MAIN_H

#ifdef __cplusplus
extern "C" {
#endif

/* Includes ------------------------------------------------------------------*/
#include "stm32g4xx_hal.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */

/* USER CODE END Includes */

/* Exported types ------------------------------------------------------------*/
/* USER CODE BEGIN ET */

/* USER CODE END ET */

/* Exported constants --------------------------------------------------------*/
/* USER CODE BEGIN EC */

/* USER CODE END EC */

/* Exported macro ------------------------------------------------------------*/
/* USER CODE BEGIN EM */

/* USER CODE END EM */

/* Exported functions prototypes ---------------------------------------------*/
void Error_Handler(void);

/* USER CODE BEGIN EFP */

/* USER CODE END EFP */

/* Private defines -----------------------------------------------------------*/
#define TSSI_RED_FAULT_Pin GPIO_PIN_13
#define TSSI_RED_FAULT_GPIO_Port GPIOC
#define TSSI_RED_EN_Pin GPIO_PIN_14
#define TSSI_RED_EN_GPIO_Port GPIOC
#define BRAKE_LIGHT_EN_Pin GPIO_PIN_10
#define BRAKE_LIGHT_EN_GPIO_Port GPIOF
#define TSSI_RED_VSNS_Pin GPIO_PIN_0
#define TSSI_RED_VSNS_GPIO_Port GPIOC
#define BOARDS_FAULT_Pin GPIO_PIN_1
#define BOARDS_FAULT_GPIO_Port GPIOC
#define BOARDS_EN_Pin GPIO_PIN_2
#define BOARDS_EN_GPIO_Port GPIOC
#define BOARDS_VSNS_Pin GPIO_PIN_3
#define BOARDS_VSNS_GPIO_Port GPIOC
#define STATUS_LED_G_Pin GPIO_PIN_0
#define STATUS_LED_G_GPIO_Port GPIOA
#define STATUS_LED_R_Pin GPIO_PIN_1
#define STATUS_LED_R_GPIO_Port GPIOA
#define STATUS_LED_B_Pin GPIO_PIN_2
#define STATUS_LED_B_GPIO_Port GPIOA
#define BRAKE_LIGHT_ISNS_Pin GPIO_PIN_3
#define BRAKE_LIGHT_ISNS_GPIO_Port GPIOA
#define EMETER_CAN_STB_Pin GPIO_PIN_4
#define EMETER_CAN_STB_GPIO_Port GPIOA
#define CRITICAL_CAN_STB_Pin GPIO_PIN_5
#define CRITICAL_CAN_STB_GPIO_Port GPIOA
#define SDWN_15_SNS_Pin GPIO_PIN_6
#define SDWN_15_SNS_GPIO_Port GPIOA
#define BRAKE_LIGHT_VSNS_Pin GPIO_PIN_7
#define BRAKE_LIGHT_VSNS_GPIO_Port GPIOA
#define BRAKE_LIGHT_FAULT_Pin GPIO_PIN_4
#define BRAKE_LIGHT_FAULT_GPIO_Port GPIOC
#define SPARE_ISNS_Pin GPIO_PIN_5
#define SPARE_ISNS_GPIO_Port GPIOC
#define SPARE_VSNS_Pin GPIO_PIN_0
#define SPARE_VSNS_GPIO_Port GPIOB
#define SDWN_14_SNS_Pin GPIO_PIN_1
#define SDWN_14_SNS_GPIO_Port GPIOB
#define SDWN_1_SNS_Pin GPIO_PIN_2
#define SDWN_1_SNS_GPIO_Port GPIOB
#define BATT_FANS2_PWM_Pin GPIO_PIN_8
#define BATT_FANS2_PWM_GPIO_Port GPIOE
#define RAD_FANS_PWM_Pin GPIO_PIN_9
#define RAD_FANS_PWM_GPIO_Port GPIOE
#define MOTOR_TEMP_SNS_Pin GPIO_PIN_10
#define MOTOR_TEMP_SNS_GPIO_Port GPIOE
#define RAD_FANS_TACH_Pin GPIO_PIN_11
#define RAD_FANS_TACH_GPIO_Port GPIOE
#define RAD_FANS_TACH_EXTI_IRQn EXTI15_10_IRQn
#define AMBIENT_TEMP_SNS_Pin GPIO_PIN_12
#define AMBIENT_TEMP_SNS_GPIO_Port GPIOE
#define BATT_FANS2_TACH_Pin GPIO_PIN_13
#define BATT_FANS2_TACH_GPIO_Port GPIOE
#define BATT_FANS2_TACH_EXTI_IRQn EXTI15_10_IRQn
#define BATT_FANS1_TACH_Pin GPIO_PIN_14
#define BATT_FANS1_TACH_GPIO_Port GPIOE
#define BATT_FANS1_TACH_EXTI_IRQn EXTI15_10_IRQn
#define BSE_SNS_Pin GPIO_PIN_15
#define BSE_SNS_GPIO_Port GPIOE
#define BATT_FANS1_FAULT_Pin GPIO_PIN_10
#define BATT_FANS1_FAULT_GPIO_Port GPIOB
#define BATT_FANS1_VSNS_Pin GPIO_PIN_11
#define BATT_FANS1_VSNS_GPIO_Port GPIOB
#define BATT_FANS1_EN_Pin GPIO_PIN_12
#define BATT_FANS1_EN_GPIO_Port GPIOB
#define BATT_FANS1_ISNS_Pin GPIO_PIN_13
#define BATT_FANS1_ISNS_GPIO_Port GPIOB
#define RAD_FANS_VSNS_Pin GPIO_PIN_14
#define RAD_FANS_VSNS_GPIO_Port GPIOB
#define RAD_FANS_ISNS_Pin GPIO_PIN_15
#define RAD_FANS_ISNS_GPIO_Port GPIOB
#define RAD_FANS_FAULT_Pin GPIO_PIN_8
#define RAD_FANS_FAULT_GPIO_Port GPIOD
#define RAD_FANS_EN_Pin GPIO_PIN_9
#define RAD_FANS_EN_GPIO_Port GPIOD
#define BATT_FANS2_FAULT_Pin GPIO_PIN_10
#define BATT_FANS2_FAULT_GPIO_Port GPIOD
#define BATT_FANS2_VSNS_Pin GPIO_PIN_11
#define BATT_FANS2_VSNS_GPIO_Port GPIOD
#define BATT_FANS2_EN_Pin GPIO_PIN_12
#define BATT_FANS2_EN_GPIO_Port GPIOD
#define BATT_FANS2_ISNS_Pin GPIO_PIN_13
#define BATT_FANS2_ISNS_GPIO_Port GPIOD
#define PUMPS_ISNS_Pin GPIO_PIN_14
#define PUMPS_ISNS_GPIO_Port GPIOD
#define PUMPS_EN_Pin GPIO_PIN_6
#define PUMPS_EN_GPIO_Port GPIOC
#define PUMPS_FAULT_Pin GPIO_PIN_7
#define PUMPS_FAULT_GPIO_Port GPIOC
#define TSSI_GREEN_EN_Pin GPIO_PIN_9
#define TSSI_GREEN_EN_GPIO_Port GPIOC
#define TSSI_GREEN_ISNS_Pin GPIO_PIN_8
#define TSSI_GREEN_ISNS_GPIO_Port GPIOA
#define TSSI_GREEN_VSNS_Pin GPIO_PIN_9
#define TSSI_GREEN_VSNS_GPIO_Port GPIOA
#define TSSI_GREEN_FAULT_Pin GPIO_PIN_10
#define TSSI_GREEN_FAULT_GPIO_Port GPIOA
#define SPARE_FAULT_Pin GPIO_PIN_6
#define SPARE_FAULT_GPIO_Port GPIOD
#define SPARE_EN_Pin GPIO_PIN_7
#define SPARE_EN_GPIO_Port GPIOD
#define BOOT0_TRIG_Pin GPIO_PIN_7
#define BOOT0_TRIG_GPIO_Port GPIOB
#define LINELOCK_FAULT_Pin GPIO_PIN_0
#define LINELOCK_FAULT_GPIO_Port GPIOE
#define LINELOCK_EN_Pin GPIO_PIN_1
#define LINELOCK_EN_GPIO_Port GPIOE

/* USER CODE BEGIN Private defines */

/* USER CODE END Private defines */

#ifdef __cplusplus
}
#endif

#endif /* __MAIN_H */
