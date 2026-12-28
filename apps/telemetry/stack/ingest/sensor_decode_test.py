"""What reaches the database and the live dashboards from the bytes of the car."""

import unittest

from stack.ingest.protobuf import artemis_pb2, can_packets_pb2
from stack.ingest.sensor_decode import (
    LatestState, car_from_headers, decode_sensor, decode_updates, payload_format,
)

STAMP_NS = 1_700_000_000_123_456_789
STAMP_MS = 1_700_000_000_123


def batch(*updates):
    """The bytes that BEVO sends: (sample time, {group: {field: value}}) pairs."""
    message = artemis_pb2.TelemetryBatch(format_version=1)
    for stamp, groups in updates:
        update = message.updates.add(sample_time_ns=stamp)
        update.values.time = stamp // 1_000_000
        for group, fields in groups.items():
            values = getattr(update.values, group)
            values.SetInParent()
            for name, value in fields.items():
                setattr(values, name, value)
                update.updated_fields.add(
                    group=update.values.DESCRIPTOR.fields_by_name[group].number,
                    field=values.DESCRIPTOR.fields_by_name[name].number,
                )
    return message


class ArtemisUpdatesTest(unittest.TestCase):
    def decode(self, message):
        return decode_updates(message.SerializeToString())

    def test_only_the_fields_that_the_car_updated_are_new_data(self):
        [row] = self.decode(batch((STAMP_NS, {"controls": {"motor_speed": 900.0}})))
        self.assertEqual(row, {"time": STAMP_MS, "sample_time_ns": STAMP_NS, "controls": {"motor_speed": 900.0}})

    def test_a_zero_is_data(self):
        [row] = self.decode(batch((STAMP_NS, {"controls": {"motor_speed": 0.0}})))
        self.assertEqual(row["controls"], {"motor_speed": 0.0})

    def test_each_wheel_speed_keeps_its_corner(self):
        corners = {"fl_wheel_speed": 1.0, "fr_wheel_speed": 2.0, "bl_wheel_speed": 3.0, "br_wheel_speed": 4.0}
        [row] = self.decode(batch((STAMP_NS, {"dynamics": corners})))
        self.assertEqual(row["dynamics"], corners)

    def test_a_batch_that_cannot_be_trusted_is_refused_whole(self):
        def good():
            return batch((STAMP_NS, {"controls": {"motor_speed": 900.0}}))

        def new_format(m): m.format_version = 2
        def no_updates(m): del m.updates[:]
        def too_many(m): m.updates.extend([m.updates[0]] * 64)
        def no_sample_time(m): m.updates[0].sample_time_ns = m.updates[0].values.time = 0
        def times_disagree(m): m.updates[0].values.time += 1
        def nothing_updated(m): del m.updates[0].updated_fields[:]
        def same_field_twice(m): m.updates[0].updated_fields.append(m.updates[0].updated_fields[0])
        def unknown_group(m): m.updates[0].updated_fields[0].group = 9999
        def unknown_field(m): m.updates[0].updated_fields[0].field = 9999
        def group_not_sent(m): m.updates[0].values.ClearField("controls")

        self.decode(good())
        for spoil in (new_format, no_updates, too_many, no_sample_time, times_disagree, nothing_updated,
                      same_field_twice, unknown_group, unknown_field, group_not_sent):
            with self.subTest(spoil.__name__):
                message = good()
                spoil(message)
                with self.assertRaises(ValueError):
                    self.decode(message)

    def test_the_largest_batch(self):
        message = batch(*((STAMP_NS + n, {"controls": {"motor_speed": float(n)}}) for n in range(64)))
        self.assertEqual([row["controls"]["motor_speed"] for row in self.decode(message)], list(range(64)))


class LatestStateTest(unittest.TestCase):
    def test_late_data_does_not_replace_newer_data(self):
        state = LatestState()

        def apply(stamp_ms, **controls):
            update = (stamp_ms * 1_000_000, {"controls": controls})
            return state.apply(decode_updates(batch(update).SerializeToString()))

        apply(2000, motor_speed=20.0)
        live = apply(1000, motor_speed=10.0, apps1_travel=1.0)
        self.assertEqual(live["controls"], {"motor_speed": 20.0, "apps1_travel": 1.0})
        self.assertEqual(live["time"], 2000)
        live = apply(3000, motor_speed=30.0)
        self.assertEqual(live["controls"], {"motor_speed": 30.0, "apps1_travel": 1.0})
        self.assertEqual(live["time"], 3000)


class HeaderTest(unittest.TestCase):
    def test_a_record_names_exactly_one_known_car(self):
        self.assertEqual(car_from_headers([("other", b"x"), ("car_type", b"Artemis")]), "Artemis")
        for headers in (None, [], [("car_type", b"Apollo")], [("car_type", b"Orion"), ("car_type", b"Artemis")]):
            with self.subTest(headers), self.assertRaises(ValueError):
                car_from_headers(headers)

    def test_artemis_records_must_name_the_native_format(self):
        native = [("payload_format", b"artemis_updates_v1")]
        self.assertEqual(payload_format(native, "Artemis"), "artemis_updates_v1")
        self.assertEqual(payload_format([], "Orion"), "snapshot_v1")
        for headers, car in (([], "Artemis"), (native, "Orion"), (native * 2, "Artemis")):
            with self.subTest(headers=headers, car=car), self.assertRaises(ValueError):
                payload_format(headers, car)


class OrionPacketTest(unittest.TestCase):
    def test_a_packet_needs_a_time_and_an_id(self):
        def decode(**fields):
            return decode_sensor(can_packets_pb2.OrionSensorData(**fields).SerializeToString(), "Orion")

        packet = decode(time=STAMP_MS, packet_id=7)
        self.assertEqual((int(packet["time"]), int(packet["packet_id"])), (STAMP_MS, 7))
        for fields in ({"time": STAMP_MS}, {"packet_id": 7}):
            with self.subTest(fields), self.assertRaises(ValueError):
                decode(**fields)


if __name__ == "__main__":
    unittest.main()
