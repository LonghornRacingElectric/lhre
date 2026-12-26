"""Unit tests for tools.sil.can_codec against the real CAN spec."""

import os
import unittest

from lib.spec.ir import loader
from lib.spec.proto import can_spec_pb2
from tools.sil.can_codec import CanCodec, CanFrame


class CanCodecTest(unittest.TestCase):
    codec: CanCodec

    @classmethod
    def setUpClass(cls) -> None:
        paths = os.environ.get("SIL_SPEC_FILES", "").split()
        if not paths:
            raise SystemExit("SIL_SPEC_FILES environment variable is required")
        cls.codec = CanCodec.from_runfiles(paths)

    def test_inverter_torque_command_round_trip(self) -> None:
        frame = self.codec.encode(
            "INVERTER_TORQUE_COMMAND",
            {
                "torque_request": -12.5,
                "enable": True,
                "direction": True,
                "torque_limit": 230.0,
            },
        )
        self.assertEqual(frame.bus, "Critical")
        self.assertEqual(frame.can_id, 192)
        self.assertEqual(len(frame.data), 8)
        name, decoded = self.codec.decode(frame)
        self.assertEqual(name, "INVERTER_TORQUE_COMMAND")
        self.assertAlmostEqual(decoded["torque_request"], -12.5, places=1)
        self.assertTrue(decoded["enable"])
        self.assertTrue(decoded["direction"])
        self.assertAlmostEqual(decoded["torque_limit"], 230.0, places=1)

    def test_enums_and_bools_round_trip(self) -> None:
        frame = self.codec.encode(
            "CONTACTOR_STATUS",
            {
                "hvc_state_machine": 2,
                "positive_hv_contactor": True,
                "negative_hv_contactor": True,
            },
        )
        self.assertEqual(frame.bus, "Critical")
        name, decoded = self.codec.decode(frame)
        self.assertEqual(name, "CONTACTOR_STATUS")
        self.assertEqual(decoded["hvc_state_machine"], 2)
        self.assertTrue(decoded["positive_hv_contactor"])
        self.assertTrue(decoded["negative_hv_contactor"])

        vcu_frame = self.codec.encode("VCU_FAULTS", {"state": "DRIVE"})
        name, decoded = self.codec.decode(vcu_frame)
        self.assertEqual(name, "VCU_FAULTS")
        self.assertEqual(decoded["state"], "DRIVE")

        ind_frame = self.codec.encode(
            "INDICATORS_SHUTDOWN_STATUS",
            {"bms_error": True, "imd_error": False},
        )
        name, decoded = self.codec.decode(ind_frame)
        self.assertEqual(name, "INDICATORS_SHUTDOWN_STATUS")
        self.assertTrue(decoded["bms_error"])
        self.assertFalse(decoded["imd_error"])

    def test_bitfield_and_scaled_bench_command(self) -> None:
        frame = self.codec.encode(
            "BENCH_TEST_COMMAND",
            {
                "command": "SET_OUTPUTS",
                "output_mask_linelock_ctrl": True,
                "output_values": 1,
                "tone_frequency": 1000,
                "tone_amplitude": 0.5,
                "tone_duration": 250,
            },
        )
        self.assertEqual(frame.bus, "Data Acq")
        name, decoded = self.codec.decode(frame)
        self.assertEqual(name, "BENCH_TEST_COMMAND")
        self.assertEqual(decoded["command"], "SET_OUTPUTS")
        self.assertTrue(decoded["output_mask_linelock_ctrl"])
        self.assertFalse(decoded["output_mask_amp_enable"])
        self.assertEqual(decoded["output_values"], 1)
        self.assertEqual(decoded["tone_frequency"], 1000)
        self.assertAlmostEqual(decoded["tone_amplitude"], 0.5, places=2)
        self.assertEqual(decoded["tone_duration"], 250)

    def test_same_can_id_disambiguated_by_bus(self) -> None:
        crit = self.codec.encode(
            "BENCH_ECHO_REQUEST_CRITICAL", {"payload": 0x1122334455667788}
        )
        data = self.codec.encode(
            "BENCH_ECHO_REQUEST_DATA", {"payload": 0xAABBCCDDEEFF0011}
        )
        self.assertEqual(crit.can_id, data.can_id)
        self.assertNotEqual(crit.bus, data.bus)
        name_c, dec_c = self.codec.decode(crit)
        name_d, dec_d = self.codec.decode(data)
        self.assertEqual(name_c, "BENCH_ECHO_REQUEST_CRITICAL")
        self.assertEqual(dec_c["payload"], 0x1122334455667788)
        self.assertEqual(name_d, "BENCH_ECHO_REQUEST_DATA")
        self.assertEqual(dec_d["payload"], 0xAABBCCDDEEFF0011)

    def test_battery_limits_and_bse3(self) -> None:
        cells = self.codec.encode(
            "BATTERY_CELL_LIMITS",
            {"min_cell_voltage": 3.9, "max_cell_voltage": 3.95},
        )
        name, decoded = self.codec.decode(cells)
        self.assertEqual(name, "BATTERY_CELL_LIMITS")
        self.assertAlmostEqual(decoded["min_cell_voltage"], 3.9, places=3)
        self.assertAlmostEqual(decoded["max_cell_voltage"], 3.95, places=3)

        bse = self.codec.encode("BSE_3", {"brake_pressure_3": 500.0})
        name, decoded = self.codec.decode(bse)
        self.assertEqual(name, "BSE_3")
        self.assertAlmostEqual(decoded["brake_pressure_3"], 500.0, delta=1.0)

    def test_big_endian_signed_synthetic_spec(self) -> None:
        spec_file = can_spec_pb2.SpecFile()
        msg = spec_file.message.add()
        msg.name = "BE_TEST"
        msg.can_id = 0x123
        msg.bus = "Critical"
        msg.dlc = 4
        sig = msg.signal.add()
        sig.name = "signed_be"
        sig.encoding.start_bit = 7
        sig.encoding.bit_length = 16
        sig.encoding.byte_order = can_spec_pb2.BIG_ENDIAN
        sig.encoding.sign = can_spec_pb2.SIGNED
        sig.encoding.scale = 0.5
        sig.encoding.offset = 1.0
        sig.logical.physical.unit = "Nm"

        codec = CanCodec(loader.Spec({"synthetic.textproto": spec_file}))
        frame = codec.encode("BE_TEST", {"signed_be": -10.5})
        # raw = round((-10.5 - 1.0) / 0.5) = -23 = 0xFFE9 big-endian.
        self.assertEqual(frame.data[:2], bytes([0xFF, 0xE9]))
        name, decoded = codec.decode(frame)
        self.assertEqual(name, "BE_TEST")
        self.assertAlmostEqual(decoded["signed_be"], -10.5, places=3)

    def test_rejects_invalid_messages_and_values(self) -> None:
        with self.assertRaises(KeyError):
            self.codec.encode("DOES_NOT_EXIST", {})
        with self.assertRaises(ValueError):
            self.codec.encode("VCU_STATE", {"no_such_signal": 1})
        with self.assertRaises(ValueError):
            self.codec.encode("VCU_FAULTS", {"state": "INVALID_ENUM"})
        with self.assertRaises(ValueError):
            self.codec.encode("BSE_3", {"brake_pressure_3": 9999999.0})
        with self.assertRaises(ValueError):
            self.codec.encode("VCU_STATE", {}, index=1)
        with self.assertRaises(KeyError):
            self.codec.decode(CanFrame(bus="Critical", can_id=0x7FE, data=bytes(8)))
        with self.assertRaises(ValueError):
            self.codec.decode_as(
                "VCU_STATE", CanFrame(bus="Critical", can_id=455, data=b"\x00")
            )


if __name__ == "__main__":
    unittest.main()
