"""The database writer must not lose a record, and must not count one that it
did not store. Kafka and the database are stand-ins. The storage itself is
tested against a real database in ingest/pool_storage_test.py."""

import contextlib
import os
import signal
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from analysis.sql_utils.models import Partitions
from stack.ingest.partition_manager import PartitionManager
from stack.ingest.protobuf import artemis_pb2
from stack.processors.db_writer import main as db_writer

CAR = ("car_type", b"Artemis")
FORMAT = ("payload_format", b"artemis_updates_v1")


def record(offset, partition=0, headers=(CAR, FORMAT)):
    """One batch of the car, sampled at 1000 ms + the offset."""
    message = artemis_pb2.TelemetryBatch(format_version=1)
    stamp_ms = 1000 + offset
    update = message.updates.add(sample_time_ns=stamp_ms * 1_000_000)
    update.values.time = stamp_ms
    update.values.controls.motor_speed = offset
    update.updated_fields.add(
        group=update.values.DESCRIPTOR.fields_by_name["controls"].number,
        field=update.values.controls.DESCRIPTOR.fields_by_name["motor_speed"].number,
    )
    return SimpleNamespace(topic="sensor_data", partition=partition, offset=offset,
                           headers=list(headers), value=message.SerializeToString())


class Broker:
    """One Kafka partition. A new consumer starts at the committed offset. The
    writer is told to stop when every record is committed, or after `polls`."""

    def __init__(self, records, polls=50):
        self.records = records
        self.polls = polls
        self.committed = 0
        self.settings = []

    def consumer(self, *topics, **settings):
        self.settings.append((topics, settings))
        broker = self

        class Consumer:
            position = broker.committed

            def poll(self, timeout_ms, max_records):
                broker.polls -= 1
                if broker.committed == len(broker.records) or broker.polls <= 0:
                    os.kill(os.getpid(), signal.SIGTERM)
                batch = broker.records[self.position:self.position + min(2, max_records)]
                self.position += len(batch)
                return {"partition": batch} if batch else {}

            def commit(self):
                broker.committed = self.position

            def close(self, autocommit):
                assert not autocommit, "a close must not commit what was not stored"

        return Consumer()


class LoopTest(unittest.TestCase):
    def run_writer(self, broker, write, **env):
        class NoWait(threading.Event):
            def wait(self, timeout=None):
                return self.is_set()

        for name in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, name, signal.getsignal(name))
        with (
            mock.patch.object(db_writer, "KafkaConsumer", broker.consumer),
            mock.patch.object(db_writer, "write_batch", write),
            mock.patch.object(db_writer.threading, "Event", NoWait),
            mock.patch.dict(os.environ, {"DB_BATCH_SECONDS": "0.01", **env}),
        ):
            db_writer.main()

    def test_every_record_is_stored_and_committed_once(self):
        broker, stored = Broker([record(n) for n in range(7)]), []
        self.run_writer(broker, lambda records, *_: stored.extend(r.offset for r in records), DB_BATCH_PACKETS="3")
        self.assertEqual(stored, list(range(7)))
        self.assertEqual(broker.committed, 7)
        # Kafka itself must never commit for us.
        [(topics, settings)] = broker.settings
        self.assertEqual(topics, ("sensor_data",))
        self.assertIs(settings["enable_auto_commit"], False)
        self.assertEqual(settings["auto_offset_reset"], "earliest")

    def test_records_of_a_failed_write_come_again(self):
        broker, stored, failures = Broker([record(n) for n in range(4)]), [], iter([False, True, True])

        def write(records, *_):
            if next(failures, False):
                raise ConnectionError("the database restarts")
            stored.extend(r.offset for r in records)

        with self.assertLogs(level="ERROR"):
            self.run_writer(broker, write, DB_BATCH_PACKETS="2")
        self.assertEqual(stored, [0, 1, 2, 3])
        self.assertEqual(broker.committed, 4)

    def test_nothing_is_committed_while_no_write_succeeds(self):
        broker = Broker([record(0)], polls=5)
        with self.assertLogs(level="ERROR"):
            self.run_writer(broker, mock.Mock(side_effect=ConnectionError("down")))
        self.assertEqual(broker.committed, 0)

    def test_a_batch_size_of_zero_is_refused(self):
        with self.assertRaises(ValueError):
            self.run_writer(Broker([]), None, DB_BATCH_PACKETS="0")


class WriteBatchTest(unittest.TestCase):
    def write(self, records):
        """What reaches the storage: [(updates, next offset of each partition)]."""
        written = []

        @contextlib.contextmanager
        def get_db(car):
            self.assertEqual(car, "Artemis")
            yield mock.MagicMock()

        with (
            mock.patch.object(db_writer, "get_db", get_db),
            mock.patch.object(db_writer, "write_updates", lambda _, updates, progress: written.append((updates, progress))),
        ):
            db_writer.write_batch(records, {}, {})
        return written

    def test_the_stored_progress_is_the_next_record_of_each_partition(self):
        [(updates, progress)] = self.write([record(5), record(6), record(2, partition=1), record(4)])
        self.assertEqual([u["controls"]["motor_speed"] for u in updates], [5, 6, 2, 4])
        self.assertEqual(progress, {("sensor_data", 0): 7, ("sensor_data", 1): 3})

    def test_a_record_that_cannot_be_read_stores_none_of_the_batch(self):
        with (
            mock.patch.object(db_writer, "write_updates") as write_updates,
            mock.patch.object(db_writer, "get_db"),
            self.assertRaises(ValueError),
        ):
            db_writer.write_batch([record(0), record(1, headers=[CAR])], {}, {})
        write_updates.assert_not_called()


class PartitionTest(unittest.TestCase):
    """A gap of more than 5 minutes starts a new recording."""

    GAP = 300_000

    def setUp(self):
        engine = create_engine("sqlite://", execution_options={"schema_translate_map": {"public": None}})
        self.addCleanup(engine.dispose)
        Partitions.__table__.create(engine)
        self.session = Session(engine, autoflush=False)
        self.addCleanup(self.session.close)

    def windows(self):
        self.session.flush()
        rows = select(Partitions.start_time, Partitions.end_time).order_by(Partitions.start_time)
        return [tuple(row) for row in self.session.execute(rows)]

    def test_a_batch_extends_or_splits_recordings(self):
        start = 1_700_000_000_000
        partitions = PartitionManager()
        partitions.record_batch(self.session, [start + 20, start, start + 10])
        self.assertEqual(self.windows(), [(start, start + 20)])
        partitions.record_batch(self.session, [start + 20 + self.GAP])
        self.assertEqual(self.windows(), [(start, start + 20 + self.GAP)])
        late, end = start + 5, start + 20 + self.GAP
        partitions.record_batch(self.session, [late, end + self.GAP + 1, end + self.GAP + 2])
        self.assertEqual(self.windows(), [(start, end), (end + self.GAP + 1, end + self.GAP + 2)])

    def test_single_packets_do_the_same(self):
        start = 1_700_000_000_000
        partitions = PartitionManager()
        for stamp in (start, start + 10, start + 5, start + 10 + self.GAP, start + 11 + 2 * self.GAP):
            partitions.record_packet_time(self.session, stamp)
            self.session.flush()
        self.assertEqual(self.windows(), [(start, start + 10 + self.GAP), (start + 11 + 2 * self.GAP,) * 2])

    def add_packets(self, *stamps):
        self.session.execute(text("CREATE TABLE packet (packet_id INTEGER PRIMARY KEY, time BIGINT)"))
        for stamp in stamps:
            self.session.execute(text("INSERT INTO packet (time) VALUES (:time)"), {"time": stamp})

    def test_a_rebuild_ends_each_recording_at_its_last_packet(self):
        start, stray, last = 1_700_000_000_000, 1_700_001_000_000, 1_700_002_000_000
        self.add_packets(last + 30, start + self.GAP, None, start, stray, last)
        self.session.add(Partitions(partition_name="old", start_time=1, end_time=2))
        self.session.flush()
        self.assertEqual(PartitionManager().rebuild(self.session), 2)
        # A gap of exactly 5 minutes does not split. The stray packet is not a recording.
        self.assertEqual(self.windows(), [(start, start + self.GAP), (last, last + 30)])

    def test_finding_the_recordings_writes_nothing(self):
        self.add_packets(1000, 2000)
        self.session.add(Partitions(partition_name="old", start_time=1, end_time=2))
        self.session.flush()
        runs = PartitionManager().find_runs(self.session)
        self.assertEqual([(run.partition_name, run.start_time, run.end_time) for run in runs],
                         [("1970-01-01 00:00:01", 1000, 2000)])
        self.assertEqual(self.windows(), [(1, 2)])

    def test_a_rebuild_with_no_recordings_keeps_the_old_ones(self):
        self.add_packets(1000)
        self.session.add(Partitions(partition_name="old", start_time=1, end_time=2))
        self.session.flush()
        self.assertEqual(PartitionManager().rebuild(self.session), 0)
        self.assertEqual(self.windows(), [(1, 2)])

    def test_a_name_does_not_depend_on_the_time_zone_of_the_computer(self):
        self.addCleanup(time.tzset)
        with mock.patch.dict(os.environ, TZ="America/Chicago"):
            time.tzset()
            PartitionManager().record_batch(self.session, [1_700_000_000_000])
        self.assertEqual(self.session.scalar(select(Partitions.partition_name)), "2023-11-14 22:13:20")


if __name__ == "__main__":
    unittest.main()
