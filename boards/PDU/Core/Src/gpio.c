/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file    gpio.c
  * @brief   This file provides code for the configuration
  *          of all used GPIO pins.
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

/* Includes ------------------------------------------------------------------*/
#include "gpio.h"

/* USER CODE BEGIN 0 */

/* USER CODE END 0 */

/*----------------------------------------------------------------------------*/
/* Configure GPIO                                                             */
/*----------------------------------------------------------------------------*/
/* USER CODE BEGIN 1 */

/* USER CODE END 1 */

/** Configure pins as
        * Analog
        * Input
        * Output
        * EVENT_OUT
        * EXTI
*/
void MX_GPIO_Init(void)
{

  GPIO_InitTypeDef GPIO_InitStruct = {0};

  /* GPIO Ports Clock Enable */
  __HAL_RCC_GPIOC_CLK_ENABLE();
  __HAL_RCC_GPIOF_CLK_ENABLE();
  __HAL_RCC_GPIOA_CLK_ENABLE();
  __HAL_RCC_GPIOB_CLK_ENABLE();
  __HAL_RCC_GPIOE_CLK_ENABLE();
  __HAL_RCC_GPIOD_CLK_ENABLE();

  /*Configure GPIO pin Output Level */
  HAL_GPIO_WritePin(GPIOC, TSSI_RED_EN_Pin|PUMPS_EN_Pin|TSSI_GREEN_EN_Pin, GPIO_PIN_RESET);

  /*Configure GPIO pin Output Level */
  HAL_GPIO_WritePin(BRAKE_LIGHT_EN_GPIO_Port, BRAKE_LIGHT_EN_Pin, GPIO_PIN_RESET);

  /*Configure GPIO pin Output Level */
  HAL_GPIO_WritePin(BOARDS_EN_GPIO_Port, BOARDS_EN_Pin, GPIO_PIN_SET);

  /*Configure GPIO pin Output Level */
  HAL_GPIO_WritePin(GPIOA, EMETER_CAN_STB_Pin|CRITICAL_CAN_STB_Pin, GPIO_PIN_SET);

  /*Configure GPIO pin Output Level */
  HAL_GPIO_WritePin(GPIOB, BATT_FANS1_EN_Pin|BOOT0_TRIG_Pin, GPIO_PIN_RESET);

  /*Configure GPIO pin Output Level */
  HAL_GPIO_WritePin(GPIOD, RAD_FANS_EN_Pin|BATT_FANS2_EN_Pin|SPARE_EN_Pin, GPIO_PIN_RESET);

  /*Configure GPIO pin Output Level */
  HAL_GPIO_WritePin(LINELOCK_EN_GPIO_Port, LINELOCK_EN_Pin, GPIO_PIN_RESET);

  /*Configure GPIO pins : TSSI_RED_FAULT_Pin BOARDS_FAULT_Pin BRAKE_LIGHT_FAULT_Pin PUMPS_FAULT_Pin */
  GPIO_InitStruct.Pin = TSSI_RED_FAULT_Pin|BOARDS_FAULT_Pin|BRAKE_LIGHT_FAULT_Pin|PUMPS_FAULT_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_INPUT;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  HAL_GPIO_Init(GPIOC, &GPIO_InitStruct);

  /*Configure GPIO pins : TSSI_RED_EN_Pin BOARDS_EN_Pin PUMPS_EN_Pin TSSI_GREEN_EN_Pin */
  GPIO_InitStruct.Pin = TSSI_RED_EN_Pin|BOARDS_EN_Pin|PUMPS_EN_Pin|TSSI_GREEN_EN_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_LOW;
  HAL_GPIO_Init(GPIOC, &GPIO_InitStruct);

  /*Configure GPIO pin : BRAKE_LIGHT_EN_Pin */
  GPIO_InitStruct.Pin = BRAKE_LIGHT_EN_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_LOW;
  HAL_GPIO_Init(BRAKE_LIGHT_EN_GPIO_Port, &GPIO_InitStruct);

  /*Configure GPIO pins : EMETER_CAN_STB_Pin CRITICAL_CAN_STB_Pin */
  GPIO_InitStruct.Pin = EMETER_CAN_STB_Pin|CRITICAL_CAN_STB_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_LOW;
  HAL_GPIO_Init(GPIOA, &GPIO_InitStruct);

  /*Configure GPIO pins : RAD_FANS_TACH_Pin BATT_FANS2_TACH_Pin BATT_FANS1_TACH_Pin */
  GPIO_InitStruct.Pin = RAD_FANS_TACH_Pin|BATT_FANS2_TACH_Pin|BATT_FANS1_TACH_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_IT_FALLING;
  GPIO_InitStruct.Pull = GPIO_PULLUP;
  HAL_GPIO_Init(GPIOE, &GPIO_InitStruct);

  /*Configure GPIO pin : BATT_FANS1_FAULT_Pin */
  GPIO_InitStruct.Pin = BATT_FANS1_FAULT_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_INPUT;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  HAL_GPIO_Init(BATT_FANS1_FAULT_GPIO_Port, &GPIO_InitStruct);

  /*Configure GPIO pins : BATT_FANS1_EN_Pin BOOT0_TRIG_Pin */
  GPIO_InitStruct.Pin = BATT_FANS1_EN_Pin|BOOT0_TRIG_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_LOW;
  HAL_GPIO_Init(GPIOB, &GPIO_InitStruct);

  /*Configure GPIO pins : RAD_FANS_FAULT_Pin BATT_FANS2_FAULT_Pin SPARE_FAULT_Pin */
  GPIO_InitStruct.Pin = RAD_FANS_FAULT_Pin|BATT_FANS2_FAULT_Pin|SPARE_FAULT_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_INPUT;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  HAL_GPIO_Init(GPIOD, &GPIO_InitStruct);

  /*Configure GPIO pins : RAD_FANS_EN_Pin BATT_FANS2_EN_Pin SPARE_EN_Pin */
  GPIO_InitStruct.Pin = RAD_FANS_EN_Pin|BATT_FANS2_EN_Pin|SPARE_EN_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_LOW;
  HAL_GPIO_Init(GPIOD, &GPIO_InitStruct);

  /*Configure GPIO pin : TSSI_GREEN_FAULT_Pin */
  GPIO_InitStruct.Pin = TSSI_GREEN_FAULT_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_INPUT;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  HAL_GPIO_Init(TSSI_GREEN_FAULT_GPIO_Port, &GPIO_InitStruct);

  /*Configure GPIO pin : LINELOCK_FAULT_Pin */
  GPIO_InitStruct.Pin = LINELOCK_FAULT_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_INPUT;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  HAL_GPIO_Init(LINELOCK_FAULT_GPIO_Port, &GPIO_InitStruct);

  /*Configure GPIO pin : LINELOCK_EN_Pin */
  GPIO_InitStruct.Pin = LINELOCK_EN_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_LOW;
  HAL_GPIO_Init(LINELOCK_EN_GPIO_Port, &GPIO_InitStruct);

  /* EXTI interrupt init*/
  HAL_NVIC_SetPriority(EXTI15_10_IRQn, 5, 0);
  HAL_NVIC_EnableIRQ(EXTI15_10_IRQn);

}

/* USER CODE BEGIN 2 */

/* USER CODE END 2 */
