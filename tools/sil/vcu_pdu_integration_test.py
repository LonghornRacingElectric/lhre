"""Multi-board SIL integration tests with real VCU, real PDU, and peer nodes."""

import os
import unittest

from tools.sil.can_codec import CanCodec, CanFrame
from tools.sil.orchestrator import SilHarness

# Match VCU (boards/VCU/App/config/params.hpp) and PDU
# (boards/PDU/App/pdu_config.hpp) 5.1k/10k BSE divider: 0.5-4.5 V = 0-3000 psi.
_SENSOR_DIVIDER_RATIO = 10.0 / (5.1 + 10.0)
_PDU_BSE3_CHANNEL = 18  # pdu::AnalogId::kBrakePressure
_PDU_STATUS_CAN_ID = 0x180
_PDU_MODE_DRIVE = 2


def _bse_pin_volts(psi: float) -> float:
    sensor_v = 0.5 + (psi / 3000.0) * (4.5 - 0.5)
    return sensor_v * _SENSOR_DIVIDER_RATIO


class VcuPduIntegrationTest(unittest.TestCase):
    codec: CanCodec
    vcu_bin: str
    pdu_bin: str
    peer_bin: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.vcu_bin = os.environ["SIL_VCU_BIN"]
        cls.pdu_bin = os.environ["SIL_PDU_BIN"]
        cls.peer_bin = os.environ["SIL_PEER_BIN"]
        spec_files = os.environ.get("SIL_SPEC_FILES", "").split()
        if not spec_files:
            raise SystemExit("SIL_SPEC_FILES environment variable is required")
        cls.codec = CanCodec.from_runfiles(spec_files)

    def _start_car(self, sim: SilHarness) -> None:
        sim.add_board("vcu", self.vcu_bin)
        sim.add_board("pdu", self.pdu_bin)
        sim.add_board("peer", self.peer_bin)
        # Real PDU is the sole sender of BSE_3 (0x1C8) on Critical.
        sim.set_gpio("peer", "send_pdu_bse3", False)
        sim.set_gpio("peer", "car_sim_enable", True)

    def _wait_for_rtd_wait(self, sim: SilHarness) -> None:
        self.assertTrue(
            sim.wait_for_gpio("vcu", "bms_error_led", False, timeout_ms=250)
        )
        self.assertFalse(sim.gpio("vcu", "imd_error_led"))
        self.assertTrue(
            sim.wait_for_gpio("pdu", "tssi_green_en", True, timeout_ms=250)
        )
        self.assertFalse(sim.gpio("pdu", "tssi_red_en"))
        sim.wait_for_can(
            message_name="VCU_FAULTS",
            sender="vcu",
            predicate=lambda f: self.codec.decode(f)[1]["state"] == "RTD_WAIT",
            timeout_ms=250,
        )

    def test_pdu_bse3_satisfies_vcu_and_vcu_brake_lights_pdu_brake_light(self) -> None:
        with SilHarness(self.codec) as sim:
            self._start_car(sim)
            bse3 = sim.wait_for_can(
                message_name="BSE_3",
                sender="pdu",
                timeout_ms=100,
            )
            self.assertEqual(bse3.bus, "Critical")

            self._wait_for_rtd_wait(sim)
            self.assertTrue(sim.gpio("pdu", "boards_en"))
            self.assertFalse(sim.gpio("pdu", "brake_light_en"))
            faults = sim.wait_for_can(message_name="VCU_FAULTS", sender="vcu", timeout_ms=200)
            self.assertFalse(self.codec.decode(faults)[1]["active_faults_pdu_timeout"])

            # Press brake on VCU -> BRAKE_PEDAL (0x1C3) turns on PDU brake light.
            sim.set_adc("vcu", "adc1", 2, volts=_bse_pin_volts(500.0))
            sim.set_adc("vcu", "adc1", 3, volts=_bse_pin_volts(500.0))
            sim.wait_for_can(
                message_name="BRAKE_PEDAL",
                sender="vcu",
                predicate=lambda f: self.codec.decode(f)[1]["brake_light_percent"] > 0.1,
                timeout_ms=100,
            )
            self.assertTrue(
                sim.wait_for_gpio("pdu", "brake_light_en", True, timeout_ms=100)
            )

            # Release brake on VCU -> PDU turns brake light back off.
            sim.set_adc("vcu", "adc1", 2, volts=_bse_pin_volts(0.0))
            sim.set_adc("vcu", "adc1", 3, volts=_bse_pin_volts(0.0))
            self.assertTrue(
                sim.wait_for_gpio("pdu", "brake_light_en", False, timeout_ms=100)
            )

    def test_vcu_drive_mode_drives_pdu_pumps_and_drive_status(self) -> None:
        with SilHarness(self.codec) as sim:
            self._start_car(sim)
            self._wait_for_rtd_wait(sim)

            sim.set_adc("vcu", "adc1", 2, volts=_bse_pin_volts(500.0))
            sim.set_adc("vcu", "adc1", 3, volts=_bse_pin_volts(500.0))
            sim.step(20)

            sim.set_gpio("vcu", "rtd_switch", False)
            self.assertTrue(
                sim.wait_for_gpio("vcu", "amp_shutdown", True, timeout_ms=100)
            )
            sim.wait_for_can(
                message_name="INVERTER_TORQUE_COMMAND",
                sender="vcu",
                predicate=lambda f: self.codec.decode(f)[1]["enable"] is True,
                timeout_ms=100,
            )
            sim.wait_for_can(
                message_name="VCU_STATE",
                sender="vcu",
                predicate=lambda f: self.codec.decode(f)[1]["prndl_state"] == 1,
                timeout_ms=100,
            )

            self.assertTrue(sim.wait_for_gpio("pdu", "pumps_en", True, timeout_ms=100))
            pdu_status = sim.wait_for_can(
                bus="Critical",
                can_id=_PDU_STATUS_CAN_ID,
                sender="pdu",
                predicate=lambda f: (f.data[6] & 0x3) == _PDU_MODE_DRIVE,
                timeout_ms=200,
            )
            self.assertEqual(pdu_status.data[6] & 0x3, _PDU_MODE_DRIVE)

    def test_hvc_bms_fault_trips_both_vcu_bms_led_and_pdu_tssi_red(self) -> None:
        with SilHarness(self.codec) as sim:
            self._start_car(sim)
            self._wait_for_rtd_wait(sim)

            sim.set_gpio("peer", "bms_fault_in", True)
            self.assertTrue(
                sim.wait_for_gpio("vcu", "bms_error_led", True, timeout_ms=100)
            )
            self.assertFalse(sim.gpio("vcu", "imd_error_led"))
            self.assertTrue(
                sim.wait_for_gpio("pdu", "tssi_green_en", False, timeout_ms=100)
            )
            self.assertTrue(
                sim.wait_for_gpio("pdu", "tssi_red_en", True, timeout_ms=100)
            )

    def test_pdu_local_bse3_pressure_flows_to_vcu_brakes_frame(self) -> None:
        with SilHarness(self.codec) as sim:
            self._start_car(sim)
            self._wait_for_rtd_wait(sim)

            sim.set_adc("pdu", "analog", _PDU_BSE3_CHANNEL, volts=_bse_pin_volts(400.0))
            # Allow PDU's EMA filter (alpha=0.3 at 100 Hz) to settle.
            sim.step(200)

            self.assertTrue(sim.gpio("pdu", "brake_light_en"))
            bse3 = sim.wait_for_can(message_name="BSE_3", sender="pdu", timeout_ms=50)
            self.assertAlmostEqual(
                self.codec.decode(bse3)[1]["brake_pressure_3"], 400.0, delta=15.0
            )
            brakes = sim.wait_for_can(message_name="BRAKES", sender="vcu", timeout_ms=50)
            self.assertAlmostEqual(
                self.codec.decode(brakes)[1]["brake_pressure_rear_post_lock"],
                400.0,
                delta=15.0,
            )

    def test_dropping_pdu_bse3_triggers_vcu_pdu_timeout_fault(self) -> None:
        with SilHarness(self.codec) as sim:
            self._start_car(sim)
            self._wait_for_rtd_wait(sim)

            def drop_bse3(frame: CanFrame) -> CanFrame | None:
                if frame.bus == "Critical" and frame.can_id == 456:
                    return None
                return frame

            sim.add_can_hook(drop_bse3)
            faults = sim.wait_for_can(
                message_name="VCU_FAULTS",
                sender="vcu",
                predicate=lambda f: self.codec.decode(f)[1]["active_faults_pdu_timeout"]
                is True,
                timeout_ms=500,
            )
            self.assertTrue(self.codec.decode(faults)[1]["active_faults_pdu_timeout"])


if __name__ == "__main__":
    unittest.main()
