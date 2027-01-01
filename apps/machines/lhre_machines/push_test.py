"""Records go from files to a real HTTP server on this computer, with the faults that a night brings."""

import contextlib
import gzip
import http.server
import io
import json
import os
import pathlib
import tempfile
import threading
import unittest
from unittest import mock

from lhre_machines import push


class Server(http.server.ThreadingHTTPServer):
    """Takes what it gets. `status` and `answer` are what it says."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.got, self.headers, self.status = [], [], 200
        self.takes = lambda body: self.status
        self.answer = {"ok": True, "status": {"at": 5, "machines": []}, "requests": []}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.headers.append((self.path, dict(self.headers)))
        self.server.got.append(json.loads(gzip.decompress(body)))
        status = self.server.takes(self.server.got[-1])
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "/other")
        self.end_headers()
        self.wfile.write(json.dumps(self.server.answer).encode())

    do_GET = do_POST

    def log_message(self, *_):
        pass


class Push(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = pathlib.Path(folder.name)
        self.outbox = self.state / "outbox"
        self.outbox.mkdir()
        (self.state / "inbox").mkdir()
        self.server = Server()
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.config = {"name": "hil", "interval": 10, "server": f"http://127.0.0.1:{self.server.server_port}"}
        self.said = io.StringIO()

    def put(self, name, record):
        text = record if isinstance(record, str) else json.dumps(record)
        (self.outbox / name).write_text(text, encoding="utf-8")

    def push(self):
        with contextlib.redirect_stderr(self.said):
            return push.Push(self.config, self.state, "invented").push()

    def left(self):
        return sorted(path.name for path in self.outbox.iterdir())

    def test_records_go_in_the_order_of_time_with_the_kind_of_the_file(self):
        (self.state / "about.json").write_text('{"role": "Simulation"}', encoding="utf-8")
        self.put("1000.5-job.json", {"id": "hil-1", "kind": "bash again.sh"})
        self.put("999.5-event.json", {"kind": "disk", "text": "für"})
        self.put("1000.25-sample.json", {"at": 1000})
        self.assertTrue(self.push())
        self.assertEqual(self.server.got, [{"machine": "hil", "about": {"role": "Simulation"}, "records": [
            {"kind": "event", "record": {"kind": "disk", "text": "für"}},
            {"kind": "sample", "record": {"at": 1000}},
            {"kind": "job", "record": {"id": "hil-1", "kind": "bash again.sh"}}]}])
        path, headers = self.server.headers[0]
        self.assertEqual((path, headers["Authorization"]), ("/ingest", "Bearer invented"))
        self.assertEqual(self.left(), [])
        self.assertEqual(json.loads((self.state / "inbox" / "status.json").read_text(encoding="utf-8")), {"at": 5, "machines": []})
        self.assertFalse(self.push())
        self.assertEqual([len(call["records"]) for call in self.server.got], [3, 0])  # No record goes two times.

    def test_it_asks_for_news_also_without_a_record(self):
        """On the Beam machine, agentd has no samples to send. But `lhre free` there shows all machines."""
        sender, clock = push.Push(self.config, self.state, "invented"), [1000.0]
        with mock.patch.object(push.time, "monotonic", lambda: clock[0]):
            self.assertFalse(sender.push())
            self.assertEqual(self.server.got, [{"machine": "hil", "about": None, "records": []}])
            self.assertTrue((self.state / "inbox" / "status.json").exists())
            for later, calls in ((30, 1), (59, 1), (60, 2), (61, 2)):
                clock[0] = 1000 + later
                sender.push()
                self.assertEqual(len(self.server.got), calls, later)

    def test_nothing_is_lost_when_the_server_does_not_take_it(self):
        self.put("1-job.json", {"id": "hil-1"})
        for status in (401, 500, 302):
            self.server.status = status
            with self.subTest(status), self.assertRaisesRegex(push.Refused, str(status)):
                self.push()
            self.assertEqual(self.left(), ["1-job.json"])
        # A redirect would carry the token to another address.
        self.assertEqual({path for path, _ in self.server.headers}, {"/ingest"})
        self.assertFalse((self.state / "inbox" / "status.json").exists())

    def test_a_half_written_record_does_not_hold_the_others(self):
        self.put("1-sample.json", "")
        self.put("2-job.json", {"id": "hil-1"})
        self.put(".3-job.json", "{")  # agentd is still writing it
        self.push()
        self.assertEqual([entry["record"] for entry in self.server.got[0]["records"]], [{"id": "hil-1"}])
        self.assertEqual(self.left(), [".3-job.json", "1-sample.broken"])
        self.assertIn("1-sample.json stays as .broken: it is not JSON", self.said.getvalue())

    def sent(self):
        return [[entry["record"] for entry in got["records"]] for got in self.server.got]

    def test_a_record_that_the_server_refuses_stays_aside(self):
        self.server.answer["refused"] = ["record 1: event: unknown kind"]
        for number in range(3):
            self.put(f"{number}-event.json", {})
        self.push()
        self.assertEqual(self.left(), ["1-event.refused"])
        self.assertIn("1-event.json stays as .refused: record 1: event: unknown kind", self.said.getvalue())

    def test_one_bad_record_does_not_hold_the_others(self):
        for status in (400, 413):
            with self.subTest(status):
                self.server.got.clear()
                self.server.takes = lambda body, status=status: status if {"bad": 1} in [
                    entry["record"] for entry in body["records"]] else 200
                for number in range(9):
                    self.put(f"{number}-job.json", {"bad": 1} if number == 6 else {"id": number})
                self.assertTrue(self.push())
                self.assertEqual(self.left(), ["6-job.refused"])
                good = [record for records in self.sent() if {"bad": 1} not in records for record in records]
                self.assertEqual(good, [{"id": number} for number in (0, 1, 2, 3, 4, 5, 7, 8)])
                self.assertIn(f"6-job.json stays as .refused: {status}", self.said.getvalue())

    def test_a_fault_in_our_config_does_not_cost_a_record(self):
        # The server answers 400 also when the token belongs to another machine.
        self.server.status = 400
        for number in range(9):
            self.put(f"{number}-job.json", {"id": number})
        with self.assertRaises(push.Refused):
            self.push()
        self.assertEqual(self.left(), [f"{number}-job.json" for number in range(9)])

    def test_a_record_that_is_too_large_is_not_even_read(self):
        self.put("1-hil-4-job.json", "x" * 4_000_001)
        self.put("2-job.json", {"id": "hil-1"})
        self.push()
        self.assertEqual(self.sent(), [[{"id": "hil-1"}]])
        self.assertEqual(self.left(), ["1-hil-4-job.refused"])

    def test_a_record_inside_itself_a_thousand_times(self):
        self.put("1-job.json", "[" * 200_000 + "]" * 200_000)
        self.put("2-job.json", {"id": "hil-1"})
        self.push()
        self.assertEqual((self.sent(), self.left()), ([[{"id": "hil-1"}]], ["1-job.broken"]))

    def test_what_is_aside_does_not_fill_the_disk(self):
        for number in range(103):
            self.put(f"{number}-job.refused", {})
            os.utime(self.outbox / f"{number}-job.refused", (number, number))
        push.trim(self.outbox, limit=0)
        self.assertEqual(len(self.left()), 100)
        self.assertNotIn("2-job.refused", self.left())

    def test_a_file_with_another_name_does_not_stop_the_rest(self):
        self.put("notes.json", {})
        self.put("2-job.json", {"id": "hil-1"})
        self.push()
        self.assertEqual(self.left(), ["notes.json"])

    def test_only_the_newest_record_of_each_job_goes(self):
        for name, rev in [("1-hil-4-job.json", 1), ("2-hil-44-job.json", 1), ("3-hil-4-job.json", 2), ("4-mark.json", 0),
                          ("5-hil-4-job.json", 3), ("6-mark.json", 0)]:
            self.put(name, {"name": name, "rev": rev})
        self.put("7-hil-4-job.json", "")  # a power cut
        self.push()
        self.assertEqual([record["name"] for record in self.sent()[0]],
                         ["2-hil-44-job.json", "4-mark.json", "5-hil-4-job.json", "6-mark.json"])
        self.assertEqual(self.left(), ["7-hil-4-job.broken"])

    def test_a_job_whose_newest_records_nobody_can_send_keeps_the_last_good_one(self):
        for bad in ('{"rev": 4, "title": "cut', "[" * 200_000, "x" * 4_000_001):
            with self.subTest(bad[:20]):
                self.server.got.clear()
                for rev in (1, 2, 3):
                    self.put(f"{rev}-hil-4-job.json", {"rev": rev})
                self.put("4-hil-4-job.json", bad)
                self.put("5-hil-4-job.json", "")
                self.push()
                self.assertEqual(self.sent(), [[{"rev": 3}]])
                self.assertEqual([name for name in self.left() if name.endswith(".json")], [])

    def test_after_a_long_gap_the_present_goes_first(self):
        for number in range(10, 16):
            self.put(f"{number}-work.json", {"at": number, "x": "x" * 900_000})
        self.put("9-sample.json", {"at": 9})
        self.put("12.5-event.json", {"at": 12.5})
        self.put("1-hil-4-job.json", {"at": 1})
        self.assertTrue(self.push())
        self.assertEqual([[record["at"] for record in records] for records in self.sent()],
                         [[1, 12.5, 14, 15], [12, 13], [9, 10, 11]])

    def test_a_full_disk_does_not_hold_the_records(self):
        self.put("1-job.json", {"id": "hil-1"})
        with mock.patch.object(push, "write", side_effect=OSError(28, "No space left on device")):
            self.assertTrue(self.push())
        self.assertEqual(self.left(), [])
        self.assertIn("No space left", self.said.getvalue())

    def test_a_long_queue_goes_in_parts(self):
        for number in range(5):
            self.put(f"{number}-hil-{number}-job.json", {"log_tail": "x" * 900_000})
        self.assertTrue(self.push())
        self.assertEqual([len(got["records"]) for got in self.server.got], [2, 2, 1])

    def test_a_call_never_has_more_records_than_the_server_takes(self):
        for number in range(2100):
            self.put(f"{number}-event.json", {})
        self.assertTrue(self.push())
        self.assertEqual([len(got["records"]) for got in self.server.got], [1000, 1000, 100])

    def test_a_part_that_the_server_did_not_keep_is_told(self):
        self.server.answer["refused"] = ["about.caps is not an object"]
        self.put("1-event.json", {})
        self.push()
        self.assertEqual(self.left(), [])
        self.assertIn("about.caps", self.said.getvalue())

    def test_one_record_above_the_size_of_a_batch_still_goes(self):
        self.put("1-job.json", {"log_tail": "x" * 2_100_000})
        self.assertTrue(self.push())
        self.assertEqual(self.left(), [])

    def test_only_old_load_and_work_go_when_the_outbox_is_full(self):
        for name, size in [("1-job.json", 500), ("2-sample.json", 100), ("3-work.json", 300), ("4-mark.json", 500),
                           ("5-event.json", 500), ("10-sample.json", 200), ("11-work.json", 200)]:
            self.put(name, "x" * size)
        kept = push.trim(self.outbox, limit=700)
        self.assertEqual([file.path.name for file in kept], ["1-job.json", "3-work.json", "4-mark.json", "5-event.json",
                                                             "10-sample.json", "11-work.json"])
        self.assertEqual(self.left(), sorted(["1-job.json", "3-work.json", "4-mark.json", "5-event.json",
                                              "10-sample.json", "11-work.json"]))
        push.trim(self.outbox, limit=699)
        self.assertNotIn("3-work.json", self.left())
        self.assertIn("1-job.json", self.left())

    def test_the_limit_holds_while_the_server_is_down(self):
        self.server.status = 500
        self.put("1-sample.json", {"at": 1})
        self.put("2-sample.json", {"at": 2})
        with mock.patch.object(push, "SAMPLES", 10), self.assertRaises(push.Refused):
            self.push()
        self.assertEqual(self.left(), ["2-sample.json"])

    def test_it_tries_less_often_while_the_server_is_down_and_sends_all_after(self):
        self.put("1-job.json", {"id": "hil-1"})
        self.put("2-sample.json", {"at": 2})
        self.server.status = 500
        slept = []

        def sleep(seconds):
            slept.append(seconds)
            if len(slept) == 9:
                self.server.status = 200
            if len(slept) == 10:
                raise KeyboardInterrupt

        with contextlib.redirect_stderr(self.said), self.assertRaises(KeyboardInterrupt):
            push.run(self.config, self.state, "invented", sleep)
        self.assertEqual(slept, [5, 10, 20, 40, 80, 160, 300, 300, 300, 5])
        self.assertEqual(self.left(), [])
        self.assertEqual(self.said.getvalue().count("\n"), 2)  # not one line for each try
        self.assertIn("500", self.said.getvalue())

    def test_no_server_at_all(self):
        self.put("1-job.json", {"id": "hil-1"})
        self.config["server"] = "http://127.0.0.1:1"
        with self.assertRaises(OSError):
            self.push()
        self.assertEqual(self.left(), ["1-job.json"])

    def test_the_program_reads_the_token_from_its_file(self):
        self.put("1-job.json", {"id": "hil-1"})
        token = self.state / "token"
        token.write_text("from the file\n", encoding="utf-8")
        config = self.state / "machine.toml"
        config.write_text(f'name = "hil"\nserver = "{self.config["server"]}"\ntoken_file = "{token.as_posix()}"\n',
                          encoding="utf-8")
        with mock.patch.object(push.time, "sleep", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            push.main([str(config), "--state", str(self.state)])
        self.assertEqual(self.server.headers[0][1]["Authorization"], "Bearer from the file")


if __name__ == "__main__":
    unittest.main()
