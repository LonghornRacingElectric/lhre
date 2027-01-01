"""Records go from files to a real HTTP server on this computer, with the faults that a night brings."""

import contextlib
import gzip
import http.server
import io
import json
import pathlib
import tempfile
import threading
import unittest
from unittest import mock

from lhr_machines import push


class Server(http.server.ThreadingHTTPServer):
    """Takes what it gets. `status` and `answer` are what it says."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.got, self.headers, self.status = [], [], 200
        self.answer = {"ok": True, "status": {"at": 5, "machines": []}, "requests": []}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.headers.append((self.path, dict(self.headers)))
        self.server.got.append(json.loads(gzip.decompress(body)))
        self.send_response(self.server.status)
        if self.server.status == 302:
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
            return push.push(self.config, self.state, "invented")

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
        self.assertEqual(len(self.server.got), 1)

    def test_nothing_is_lost_when_the_server_does_not_take_it(self):
        self.put("1-job.json", {"id": "hil-1"})
        for status in (401, 400, 500, 302):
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
        self.assertIn("1-sample.json is not JSON", self.said.getvalue())

    def test_a_record_that_the_server_refuses_is_told(self):
        self.server.answer["refused"] = ["record 0: event: unknown kind"]
        self.put("1-event.json", {})
        self.push()
        self.assertEqual(self.left(), [])
        self.assertIn("unknown kind", self.said.getvalue())

    def test_a_long_queue_goes_in_parts(self):
        for number in range(5):
            self.put(f"{number}-job.json", {"log_tail": "x" * 900_000})
        while self.push():
            pass
        self.assertEqual([len(got["records"]) for got in self.server.got], [2, 2, 1])

    def test_one_record_above_the_size_of_a_batch_still_goes(self):
        self.put("1-job.json", {"log_tail": "x" * 2_100_000})
        self.assertTrue(self.push())
        self.assertEqual(self.left(), [])

    def test_only_old_load_and_work_go_when_the_outbox_is_full(self):
        for name, size in [("1-job.json", 500), ("2-sample.json", 100), ("3-work.json", 300), ("4-mark.json", 500),
                           ("5-event.json", 500), ("10-sample.json", 200), ("11-work.json", 200)]:
            self.put(name, "x" * size)
        push.trim(self.outbox, limit=700)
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
