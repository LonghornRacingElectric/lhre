"""End-to-end multi-process host integration tests (SIL)."""

import sys
import unittest

from tools.sil.can_codec import CanCodec, CanFrame
from tools.sil.orchestrator import SilHarness

# Match boards/VCU/App/config/params.hpp defaults for 500 psi brake pressure.
_SENSOR_DIVIDER_RATIO = 10.0 / (5.1 + 10.0)
_BRAKE_500_PSI_SOURCE_V = 0.5 + (500.0 / 3000.0) * (4.5 - 0.5)
_BRAKE_500_PSI_PIN_V = _BRAKE_500_PSI_SOURCE_V * _SENSOR_DIVIDER_RATIO

_CRITICAL_ECHO_PAYLOAD = 0x1122334455667788
_DATA_ECHO_PAYLOAD = 0xAABBCCDDEEFF0011


class SilIntegrationTest(unittest.TestCase):
    codec: CanCodec
    vcu_bin: str
    vcu_bringup_bin: str
    peer_bin: str

    @classmethod
    def setUpClass(cls) -> None:
        if len(sys.argv) < 5:
            raise SystemExit(
                "usage: integration_test.py <vcu_sil_node> "
                "<vcu_bringup_sil_node> <test_peer_node> <spec files...>"
            )
        cls.vcu_bin = sys.argv[1]
        cls.vcu_bringup_bin = sys.argv[2]
        cls.peer_bin = sys.argv[3]
        cls.codec = CanCodec.from_runfiles(sys.argv[4:])

    def test_board_to_board_can_ack_and_gpio_reaction(self) -> None:
        with SilHarness(self.codec) as sim:
            sim.add_board("vcu_bringup", self.vcu_bringup_bin)
            sim.add_board("peer", self.peer_bin)
            self.assertFalse(sim.gpio("peer", "echo_ack_led"))

            mark = sim.can_mark()
            sim.set_gpio("peer", "send_echo", True)
            ack = sim.wait_for_can(
                message_name="VCU_ECHO_REPLY_CRITICAL",
                sender="vcu_bringup",
                since_index=mark,
                timeout_ms=100,
            )
            _, decoded = self.codec.decode(ack)
            self.assertEqual(decoded["payload"], _CRITICAL_ECHO_PAYLOAD)
            self.assertTrue(sim.wait_for_gpio("peer", "echo_ack_led", True, timeout_ms=50))

    def test_can_packet_drives_gpio_pin_high_and_low(self) -> None:
        with SilHarness(self.codec) as sim:
            sim.add_board("vcu_bringup", self.vcu_bringup_bin)
            self.assertFalse(sim.gpio("vcu_bringup", "linelock_ctrl"))

            sim.send_message(
                "BENCH_TEST_COMMAND",
                {
                    "command": "SET_OUTPUTS",
                    "output_mask_linelock_ctrl": True,
                    "output_values": 1,
                },
            )
            self.assertTrue(
                sim.wait_for_gpio("vcu_bringup", "linelock_ctrl", True, timeout_ms=50)
            )

            sim.send_message("BENCH_TEST_COMMAND", {"command": "RELEASE_OUTPUTS"})
            self.assertTrue(
                sim.wait_for_gpio("vcu_bringup", "linelock_ctrl", False, timeout_ms=50)
            )

    def test_bus_isolation_between_critical_and_data(self) -> None:
        with SilHarness(self.codec) as sim:
            sim.add_board("vcu_bringup", self.vcu_bringup_bin)
            sim.add_board("peer", self.peer_bin)

            mark = sim.can_mark()
            sim.set_gpio("peer", "send_data_echo", True)
            ack = sim.wait_for_can(
                message_name="VCU_ECHO_REPLY_DATA",
                sender="vcu_bringup",
                since_index=mark,
                timeout_ms=100,
            )
            _, decoded = self.codec.decode(ack)
            self.assertEqual(decoded["payload"], _DATA_ECHO_PAYLOAD)
            self.assertTrue(sim.wait_for_gpio("peer", "data_ack_led", True, timeout_ms=50))
            self.assertFalse(sim.gpio("peer", "echo_ack_led"))
            self.assertEqual(
                sim.frames(bus="Critical", can_id=474, since_index=mark), []
            )

    def test_vcu_and_peer_rtd_drive_and_bms_fault_led(self) -> None:
        with SilHarness(self.codec) as sim:
            sim.add_board("vcu", self.vcu_bin)
            sim.add_board("peer", self.peer_bin)

            # Boot-safe defaults before any HVC frames arrive.
            self.assertTrue(sim.gpio("vcu", "bms_error_led"))
            self.assertTrue(sim.gpio("vcu", "imd_error_led"))
            self.assertFalse(sim.gpio("vcu", "amp_shutdown"))

            sim.set_gpio("peer", "car_sim_enable", True)
            self.assertTrue(
                sim.wait_for_gpio("vcu", "bms_error_led", False, timeout_ms=200)
            )
            self.assertFalse(sim.gpio("vcu", "imd_error_led"))
            self.assertTrue(sim.wait_for_gpio("peer", "vcu_seen_led", True, timeout_ms=50))

            rtd_wait = sim.wait_for_can(
                message_name="VCU_FAULTS",
                sender="vcu",
                predicate=lambda f: self.codec.decode(f)[1]["state"] == "RTD_WAIT",
                timeout_ms=250,
            )
            self.assertEqual(rtd_wait.bus, "Critical")

            # Apply brake pressure (~500 psi) on BSE1 (ch 2) and BSE2 (ch 3).
            sim.set_adc("vcu", "adc1", 2, volts=_BRAKE_500_PSI_PIN_V)
            sim.set_adc("vcu", "adc1", 3, volts=_BRAKE_500_PSI_PIN_V)
            sim.step(20)

            # Active-low RTD switch press drives VCU into DRIVE and enables amp.
            sim.set_gpio("vcu", "rtd_switch", False)
            self.assertTrue(
                sim.wait_for_gpio("vcu", "amp_shutdown", True, timeout_ms=100)
            )
            drive_cmd = sim.wait_for_can(
                message_name="INVERTER_TORQUE_COMMAND",
                sender="vcu",
                predicate=lambda f: self.codec.decode(f)[1]["enable"] is True,
                timeout_ms=100,
            )
            self.assertTrue(self.codec.decode(drive_cmd)[1]["enable"])

            # BMS fault from peer lights only BMS LED on the real VCU.
            sim.set_gpio("peer", "bms_fault_in", True)
            self.assertTrue(
                sim.wait_for_gpio("vcu", "bms_error_led", True, timeout_ms=100)
            )
            self.assertFalse(sim.gpio("vcu", "imd_error_led"))

    def test_can_hook_fault_injection_and_error_edges(self) -> None:
        with SilHarness(self.codec) as sim:
            sim.add_board("vcu", self.vcu_bin)
            sim.add_board("peer", self.peer_bin)
            sim.set_gpio("peer", "car_sim_enable", True)
            self.assertTrue(
                sim.wait_for_gpio("vcu", "bms_error_led", False, timeout_ms=200)
            )
            self.assertFalse(sim.gpio("vcu", "imd_error_led"))

            # Drop INDICATORS_SHUTDOWN_STATUS (ID 308) from peer to force timeout.
            def drop_indicators(frame: CanFrame) -> CanFrame | None:
                if frame.bus == "Critical" and frame.can_id == 308:
                    return None
                return frame

            sim.add_can_hook(drop_indicators)
            self.assertTrue(
                sim.wait_for_gpio("vcu", "bms_error_led", True, timeout_ms=1000)
            )
            self.assertTrue(
                sim.wait_for_gpio("vcu", "imd_error_led", True, timeout_ms=1000)
            )

            with self.assertRaises(AssertionError):
                sim.wait_for_can(bus="Critical", can_id=0x7F0, timeout_ms=10)
            with self.assertRaises(AssertionError):
                sim.wait_for_gpio("vcu", "linelock_ctrl", True, timeout_ms=10)
            with self.assertRaises(KeyError):
                sim.set_gpio("no_such_board", "pin", True)
            with self.assertRaises(KeyError):
                sim.set_gpio("vcu", "no_such_pin", True)
            with self.assertRaises(KeyError):
                sim.set_adc("vcu", "no_such_adc", 0, counts=0)
            with self.assertRaises(ValueError):
                sim.set_adc("vcu", "adc1", 99, counts=0)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
