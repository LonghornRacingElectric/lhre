#pragma once

#include "lhal/stm32/can.hpp"
#include "pdu_io.hpp"

namespace pdu::board {

// Bus-off detection and recovery for one FDCAN controller. On bus-off the
// controller parks itself in INIT and stays off the bus until software
// lets it go; leaving INIT starts the standard recovery (128 × 11
// recessive bits). The HAL only starts from READY, hence Stop first.
// Filters and notifications survive.
class FdcanHealth final : public CanHealth {
 public:
  explicit FdcanHealth(lhal::stm32::Can* can) : can_(can) {}

  bool BusOff() override {
    FDCAN_ProtocolStatusTypeDef status = {};
    return HAL_FDCAN_GetProtocolStatus(can_->handle(), &status) == HAL_OK &&
           status.BusOff != 0U;
  }

  void Restart() override {
    HAL_FDCAN_Stop(can_->handle());
    can_->Start();
  }

 private:
  lhal::stm32::Can* can_;
};

}  // namespace pdu::board
