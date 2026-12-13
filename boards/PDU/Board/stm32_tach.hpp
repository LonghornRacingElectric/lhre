#pragma once

#include "pdu_io.hpp"

namespace pdu::board {

// Fan tach edge counts from the EXTI interrupts on PE11 (radiator fans),
// PE14 (battery fans 1) and PE13 (battery fans 2), falling edges with the
// MCU's pull-ups (PDU.ioc): the fans' tach outputs are open-collector.
class Stm32Tach final : public TachInputs {
 public:
  uint32_t PulseCount(TachId id) override;
};

}  // namespace pdu::board
