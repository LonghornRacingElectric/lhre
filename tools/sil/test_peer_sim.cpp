// Small peer SIL node used to exercise multi-binary CAN routing and GPIO
// reactions against the VCU SIL nodes.

#include <cstdint>

#include "lhre_can_bench.hpp"
#include "lhre_can_dui.hpp"
#include "lhre_can_hvc.hpp"
#include "lhre_can_inverter.hpp"
#include "lhre_can_pdu.hpp"
#include "lhre_can_vcu.hpp"
#include "tools/sil/node.hpp"

namespace {

constexpr uint64_t kCriticalEchoPayload = 0x1122334455667788ULL;
constexpr uint64_t kDataEchoPayload = 0xAABBCCDDEEFF0011ULL;

void SendCarFrames(lhal::host::Can* critical, bool bms_fault, bool imd_fault,
                   bool send_bse3, uint32_t now_ms) {
  if (now_ms % 5u == 0u) {
    lhre::can::hvc::ContactorStatus cs;
    cs.hvc_state_machine =
        static_cast<uint8_t>(lhre::can::HvcState::kEnergized);
    cs.positive_hv_contactor = true;
    cs.negative_hv_contactor = true;
    critical->Send(cs.ToFrame());

    lhre::can::hvc::BatteryCellLimits cells;
    cells.set_min_cell_voltage(3.9f);
    cells.set_max_cell_voltage(3.95f);
    critical->Send(cells.ToFrame());

    lhre::can::hvc::IndicatorsShutdownStatus ind;
    ind.bms_error = bms_fault;
    ind.imd_error = imd_fault;
    critical->Send(ind.ToFrame());

    critical->Send(lhre::can::inverter::InverterFaults{}.ToFrame());
    critical->Send(lhre::can::inverter::InverterDetails{}.ToFrame());
    critical->Send(lhre::can::inverter::InverterSpeed{}.ToFrame());

    lhre::can::inverter::InverterVoltage v;
    v.set_dc_bus_voltage(500.0f);
    critical->Send(v.ToFrame());

    if (send_bse3) {
      lhre::can::pdu::Bse3 bse;
      bse.set_brake_pressure_3(0.0f);
      critical->Send(bse.ToFrame());
    }

    critical->Send(lhre::can::dui::DuiDriverInputs{}.ToFrame());
  }
  if (now_ms % 100u == 0u) {
    critical->Send(lhre::can::inverter::InverterCurrent{}.ToFrame());
  }
}

}  // namespace

int main(int argc, char** argv) {
  lhre::sil::HostNode node("peer");

  lhal::host::Can* critical = node.AddCan("Critical");
  lhal::host::Can* data = node.AddCan("Data Acq");

  lhal::host::Gpio* send_echo = node.AddGpioInput("send_echo");
  lhal::host::Gpio* send_data_echo = node.AddGpioInput("send_data_echo");
  lhal::host::Gpio* car_sim_enable = node.AddGpioInput("car_sim_enable");
  lhal::host::Gpio* bms_fault_in = node.AddGpioInput("bms_fault_in");
  lhal::host::Gpio* imd_fault_in = node.AddGpioInput("imd_fault_in");
  lhal::host::Gpio* send_pdu_bse3 = node.AddGpioInput("send_pdu_bse3", true);

  lhal::host::Gpio* echo_ack_led = node.AddGpioOutput("echo_ack_led");
  lhal::host::Gpio* data_ack_led = node.AddGpioOutput("data_ack_led");
  lhal::host::Gpio* vcu_seen_led = node.AddGpioOutput("vcu_seen_led");

  bool prev_send_echo = false;
  bool prev_send_data_echo = false;

  return node.Run(argc, argv, [&](uint32_t now_ms) {
    lhal::CanFrame frame;
    while (critical->Receive(&frame)) {
      if (lhre::can::vcu::VcuEchoReplyCritical::Matches(frame.id) &&
          frame.len >= lhre::can::vcu::VcuEchoReplyCritical::kDlc) {
        const auto reply =
            lhre::can::vcu::VcuEchoReplyCritical::FromFrame(frame);
        if (reply.payload == kCriticalEchoPayload) {
          echo_ack_led->Write(true);
        }
      }
      if (lhre::can::vcu::VcuState::Matches(frame.id)) {
        vcu_seen_led->Write(true);
      }
    }
    while (data->Receive(&frame)) {
      if (lhre::can::vcu::VcuEchoReplyData::Matches(frame.id) &&
          frame.len >= lhre::can::vcu::VcuEchoReplyData::kDlc) {
        const auto reply = lhre::can::vcu::VcuEchoReplyData::FromFrame(frame);
        if (reply.payload == kDataEchoPayload) {
          data_ack_led->Write(true);
        }
      }
    }

    const bool cur_send_echo = send_echo->Read();
    if (cur_send_echo && !prev_send_echo) {
      lhre::can::bench::BenchEchoRequestCritical req;
      req.payload = kCriticalEchoPayload;
      critical->Send(req.ToFrame());
    }
    prev_send_echo = cur_send_echo;

    const bool cur_send_data_echo = send_data_echo->Read();
    if (cur_send_data_echo && !prev_send_data_echo) {
      lhre::can::bench::BenchEchoRequestData req;
      req.payload = kDataEchoPayload;
      data->Send(req.ToFrame());
    }
    prev_send_data_echo = cur_send_data_echo;

    if (car_sim_enable->Read()) {
      SendCarFrames(critical, bms_fault_in->Read(), imd_fault_in->Read(),
                    send_pdu_bse3->Read(), now_ms);
    }
  });
}
