"""What a machine or the bot sends, over HTTP as they do, and what the API then shows."""

import gzip
import http.client
import json
import unittest

from lhre_machines.server import ingest
from lhre_machines.server.for_tests import ABOUT, NOW, Running, entries, example, job, mark, sample, sent


class Batches(unittest.TestCase):
    def setUp(self):
        self.running = Running(self)
        self.post, self.send, self.get = self.running.post, self.running.send, self.running.get

    def machine(self, name="hil"):
        return self.get(f"/api/v1/machines/{name}")[1]

    def test_each_example_arrives_and_can_be_read(self):
        event = {"machine": "hil", "at": NOW - 5, "kind": "disk", "text": "Disk /data failed to mount"}
        batch = (entries("sample", [example("sample.json")]) + entries("work", [example("work.json")])
                 + entries("job", [example("job.json"), example("job_failed.json")]) + entries("event", [event])
                 + entries("mark", [mark(state="reserved")]))
        status, answer = self.post({"machine": "hil", "about": ABOUT, "records": batch})
        self.assertEqual((status, answer["ok"], answer["refused"], answer["requests"]), (200, True, [], []))
        machine = self.machine()
        self.assertEqual(machine["sample"], sent("sample.json"))
        self.assertEqual(machine["work"], {**sent("work.json"), "folders": None} if "folders" in machine["work"] else sent("work.json"))
        self.assertEqual(machine["events"], [event])
        self.assertEqual(machine["mark"]["person"], "Ben Ortiz")
        self.assertEqual({k: machine[k] for k in ("role", "os", "cpu", "threads", "gpu", "version")},
                         {k: ABOUT[k] for k in ("role", "os", "cpu", "threads", "gpu", "version")})
        self.assertEqual(machine["caps"], {"max_threads": 40, "max_memory": None, "allow_exclusive": True,
                                           "low_priority": False, "ask": None})
        for name in ("job.json", "job_failed.json"):
            shown = self.get(f"/api/v1/jobs/{example(name)['id']}")[1]
            shown.pop("load")
            self.assertEqual(shown, example(name))

    def test_the_answer_has_the_status_of_all_machines(self):
        self.send("sample", sample(NOW - 5, machine="jet-sone"), sender="jet-sone")
        status = self.send("sample", sample(NOW - 4))
        self.assertEqual([m["name"] for m in status["machines"]], ["red-mesa", "bevo-orion", "hil", "jet-sone"])
        self.assertEqual(status, self.get("/api/v1/now")[1])

    def test_what_a_machine_says_about_itself_wins_over_the_config(self):
        config = {"machine": [{"name": "hil", "role": "Old role", "os": "Old", "takes_jobs": False, "tailscale": "x"}]}
        running = Running(self, config=config)
        running.post({"machine": "hil", "about": {**ABOUT, "os": None}, "records": []})
        machine = running.get("/api/v1/machines/hil")[1]
        self.assertEqual([machine[k] for k in ("role", "os", "takes_jobs")], ["Simulation and CI", "Old", True])

    def test_the_config_gives_the_caps_that_a_machine_does_not_say(self):
        config = {"machine": [{"name": "hil", "caps": {"max_threads": 64, "ask": "production"}, "tailscale": "x"}]}
        for said, threads in (({}, 64), (None, 64), ({"max_threads": None}, 64), ({"max_threads": 12}, 12)):
            running = Running(self, config=config)
            running.post({"machine": "hil", "about": {**ABOUT, "caps": said}, "records": []})
            caps = running.get("/api/v1/machines/hil")[1]["caps"]
            self.assertEqual((caps["max_threads"], caps["ask"], caps["max_memory"]), (threads, "production", None), said)

    def test_the_bot_sends_plain_json_and_is_no_machine(self):
        status, answer = self.post({"machine": "bot", "records": []}, "token-of-bot", pack=bytes)
        self.assertEqual((status, [m["name"] for m in answer["status"]["machines"]]), (200, ["red-mesa", "bevo-orion"]))
        self.post({"machine": "bot", "records": entries("mark", [mark("red-mesa", "reserved")])}, "token-of-bot", pack=bytes)
        self.assertEqual(self.machine("red-mesa")["mark"]["state"], "reserved")
        answer = self.post({"machine": "bot", "records": entries("sample", [sample(NOW)])}, "token-of-bot")[1]
        self.assertIn("bot cannot send a record of 'hil'", answer["refused"][0])

    def test_only_the_token_of_the_machine_opens_the_door(self):
        batch = {"machine": "hil", "records": entries("sample", [sample(NOW)])}
        for token in ("", "token-of-hi", "token-of-hill", "TOKEN-OF-HIL", "tökén"):
            with self.subTest(token):
                data = gzip.compress(json.dumps(batch).encode())
                header = {"Authorization": f"Bearer {token}".encode()}
                self.assertEqual(self.running.ask(self.running.door, "POST", "/ingest", data, header)[0], 401)
        self.assertEqual(self.running.ask(self.running.door, "POST", "/ingest", b"{}")[0], 401)
        status, answer = self.post(batch, "token-of-jet")
        self.assertEqual((status, answer["error"]), (400, "this token belongs to jet-sone, not to 'hil'"))
        self.assertEqual(self.running.store.machines(), {})

    def test_a_record_of_another_machine_is_refused_and_the_others_stay(self):
        event = {"machine": "jet-sone", "at": NOW, "kind": "boot", "text": "Started"}
        batch = (entries("sample", [sample(NOW - 5), sample(NOW - 5, machine="jet-sone")])
                 + entries("work", [{**example("work.json"), "machine": "jet-sone"}])
                 + entries("job", [job(machine="jet-sone"), {**job(), "id": "jet-sone-430"}, job(431)])
                 + entries("event", [event]))
        status, answer = self.post({"machine": "hil", "records": batch})
        self.assertEqual((status, len(answer["refused"])), (200, 5))
        self.assertEqual(list(self.running.store.machines()), ["hil"])
        self.assertEqual([j["id"] for j in answer["status"]["jobs"]], ["hil-431"])

    def test_a_mark_may_name_another_machine_but_not_an_unknown_one(self):
        self.send("mark", mark("red-mesa", "exclusive"))
        self.assertEqual(self.machine("red-mesa")["mark"]["state"], "exclusive")
        answer = self.post({"machine": "hil", "records": entries("mark", [mark("red-messa")])})[1]
        self.assertEqual(answer["refused"], ["record 0: mark: no machine has the name 'red-messa'"])

    def test_the_newest_mark_wins_in_any_order(self):
        self.send("mark", mark(state="closed", from_at=NOW - 10), mark(state="paused", from_at=NOW - 20))
        self.assertEqual(self.machine()["mark"]["state"], "closed")
        self.send("mark", mark(state="open", from_at=NOW - 5))
        self.assertEqual(self.machine()["mark"]["state"], "open")
        self.assertEqual([m["state"] for m in self.machine()["marks"]], ["open", "closed", "paused"])

    def test_an_old_mark_that_comes_again_does_not_win(self):
        first, second = mark(state="closed"), mark(state="reserved")
        self.send("mark", first, second)
        self.send("mark", first)
        self.assertEqual([m["state"] for m in self.machine()["marks"]], ["reserved", "closed"])

    def test_the_same_batch_two_times_changes_nothing(self):
        records = [sample(NOW - 30 + 10 * i, filed=i, jobs={"hil-430": i}) for i in (0, 1, 2)]
        event = {"machine": "hil", "at": NOW - 5, "kind": "boot", "text": "Started"}
        batch = {"machine": "hil", "records": entries("sample", records) + entries("job", [job()])
                 + entries("work", [example("work.json")]) + entries("event", [event]) + entries("mark", [mark()])}
        self.assertEqual(self.post(batch)[0], 200)
        first, load = self.machine(), self.get(f"/api/v1/machines/hil/load?from={NOW - 120}")[1]
        self.assertEqual(self.post(batch)[0], 200)
        self.assertEqual(self.machine(), first)
        self.assertEqual(self.get(f"/api/v1/machines/hil/load?from={NOW - 120}")[1], load)

    def test_the_highest_rev_of_a_job_wins(self):
        self.send("job", job(rev=7, title="seven"))
        for rev, title, shown in [(6, "six", "seven"), (7, "again", "seven"), (8, "eight", "eight"), (7, "late", "eight")]:
            self.send("job", job(rev=rev, title=title))
            self.assertEqual(self.get("/api/v1/jobs/hil-430")[1]["title"], shown)

    def test_a_number_that_comes_again_does_not_replace_the_old_job(self):
        self.send("job", job(title="old"))
        answer = self.post({"machine": "hil", "records": entries("job", [job(rev=99, title="new", filed_at=NOW)])})[1]
        self.assertEqual(answer["refused"], ["job hil-430: another job already has this number"])
        self.assertEqual(self.get("/api/v1/jobs/hil-430")[1]["title"], "old")

    def test_a_bad_record_is_refused_and_breaks_nothing(self):
        good = sample(NOW - 5)
        bad = {
            "sample": [{**good, "at": "now"}, {**good, "at": NOW + 301}, {**good, "interval": None}, {**good, "gpu": None},
                       {**good, "disks": [{"mount": "/"}]}, {**good, "temps": {"cpu": "hot"}},
                       {**good, "cpu": {**good["cpu"], "busy": 99}}, {**good, "cpu": {**good["cpu"], "by_owner": {}}},
                       {**good, "cpu": {**good["cpu"], "by_job": {"hil-1": "x"}}}, {**good, "at": 10**30}, {**good, "at": True},
                       {**good, "schema": 2}],
            "work": [{**example("work.json"), "groups": None}, {**example("work.json"), "groups": [1]}],
            "job": [job(state="done"), job(state=None), job(filed_at=None), job(filed_at="x"), job(filed_at=NOW + 86401), job(filed_at=1e999), {**job(), "id": "hil-"}, {**job(), "id": 5}, {**job(), "id": "hil-4/../x"}, {"machine": "hil"}],
            "mark": [mark(state="mine"), mark(from_at=None), mark(until_at="soon"), mark(via="post"), mark(from_at=NOW + 301)],
            "event": [{"machine": "hil", "at": NOW, "kind": "party", "text": "x"}, {"machine": "hil", "at": NOW, "kind": "boot"}],
        }
        batch = [entry for kind, records in bad.items() for entry in entries(kind, records)]
        batch += [None, 5, {}, {"kind": "sample"}, {"kind": "check", "record": {}}, {"kind": ["sample"], "record": {}}]
        status, answer = self.post({"machine": "hil", "records": [*batch, *entries("sample", [good])]})
        refused = [int(text.split(":")[0].removeprefix("record ")) for text in answer["refused"]]
        self.assertEqual((status, refused), (200, list(range(len(batch)))))
        self.assertEqual(self.machine()["sample"]["at"], NOW - 5)
        self.assertEqual(self.get("/api/v1/jobs")[1]["jobs"], [])

    def test_no_wrong_field_breaks_the_answers(self):
        """Each field of each record once absent and once with each wrong value. Taken or refused, the API goes on."""
        work = example("work.json")
        work["groups"] = work["groups"][2:3]
        unit = {"name": "gate", "started_at": NOW - 9, "ended_at": NOW - 5, "exit_code": 1}
        records = {"sample": sample(NOW, jobs={"hil-430": 0.1}), "work": work, "mark": mark(state="exclusive", job="hil-430"),
                   "job": {**job(), "units": {"total": 2, "done": 2, "failed": 1, "parallel": 1, "items": [unit]}},
                   "event": {"machine": "hil", "at": NOW, "kind": "disk", "text": "x"}}

        def paths(value):
            for key in value if isinstance(value, dict) else range(len(value)):
                yield [key]
                if isinstance(value[key], (dict, list)):
                    yield from ([key, *more] for more in paths(value[key]))

        def changed(value, path, other):
            head, *rest = path
            copy = value.copy()
            if rest:
                copy[head] = changed(value[head], rest, other)
            elif other == "absent":
                del copy[head]
            else:
                copy[head] = other
            return copy

        # The site made an element of the page from an object in place of a text.
        others = ("absent", None, "x", -1, 0.5, True, [], {}, [None], {"tag": "meta"}, 1e999, 10**18, "x\x1b[2J", ["x"])
        number, taken, view = 0, dict.fromkeys(records, 0), self.running.view
        for kind, record in records.items():
            for path in paths(record):
                for other in others:
                    number += 1
                    # Each record is newer than the one before, so the answers use it.
                    for name in {"sample": ["at"], "work": ["at"], "event": ["at"], "mark": ["from_at"]}.get(kind, []):
                        record[name] = NOW - 9000 + number
                    if kind == "job":
                        record["id"] = f"hil-{number}"
                    wrong = changed(record, path, other)
                    try:
                        good = ingest.check({"kind": kind, "record": wrong}, "hil", self.running.door.known(), NOW)
                    except ingest.Invalid:
                        continue
                    with self.subTest(kind=kind, path=path, other=other):
                        taken[kind] += not self.running.store.add("hil", None, [good], NOW)
                        overview = view.now()
                        answers = [overview, view.machine("hil", overview), view.jobs(limit=1), view.load("hil", NOW - 9000)]
                        if kind == "job":
                            answers.append(view.job(wrong["id"]))
                        text = json.dumps(answers, allow_nan=False)
                        self.assertNotIn('"tag"', text)
                        if path != ["log_tail"]:
                            self.assertNotIn("\\u001b", text)
                        self.running.store.writer.execute("DELETE FROM job")  # Or each answer has hundreds of them.
        self.assertGreaterEqual(min(taken.values()), 2, taken)

    def test_a_body_that_is_no_batch_is_an_error(self):
        for body in (b"", b"{", b"[]", b"{}", b'{"records": {}}', b"[" * 10**5,
                     b'{"machine": "hil", "records": [], "want": "people"}'):
            with self.subTest(body[:40]):
                self.assertEqual(self.post(body)[0], 400)
        good = gzip.compress(b'{"machine": "hil", "records": []}')
        self.assertEqual(self.post(good[:-9], pack=bytes)[0], 400)
        self.assertEqual(self.post(good, pack=bytes)[0], 200)

    def test_sizes_have_limits(self):
        bomb = gzip.compress(b" " * (ingest.UNPACKED + 1))
        self.assertLess(len(bomb), 10000)
        status, answer = self.post(bomb, pack=bytes)
        self.assertEqual((status, answer["error"]), (413, f"the body has more than {ingest.UNPACKED} bytes"))
        status, answer = self.post(b"x" * (ingest.BODY + 1), pack=bytes)
        self.assertEqual((status, answer["error"]), (413, f"the body is over {ingest.BODY} bytes"))

    def test_a_number_that_is_not_a_number_becomes_unknown(self):
        good = sample(NOW - 5)
        batch = entries("sample", [{**good, "cpu": {**good["cpu"], "pressure": float("nan")}}, {**good, "at": float("inf")}])
        answer = self.post({"machine": "hil", "records": batch})[1]
        self.assertEqual(answer["refused"], ["record 1: sample at is missing"])
        self.assertIsNone(self.machine()["sample"]["cpu"]["pressure"])

    def test_bytes_that_are_not_text_do_not_stop_a_record(self):
        work = example("work.json")
        work["groups"][0]["title"] = "a\udcff<script>"
        self.send("work", work)
        self.assertEqual(self.machine()["work"]["groups"][0]["title"], "a?<script>")

    def test_the_large_folders_stay_until_the_next_list(self):
        folders = [{"path": "~/agents", "used": 212 * 10**9, "person": None}]
        work = example("work.json")
        self.send("sample", sample(NOW - 5))
        self.send("work", {**work, "folders": folders})
        self.send("work", {**work, "at": work["at"] + 30})
        machine = self.machine()
        self.assertEqual((machine["folders"], machine["work"]["at"]), (folders, work["at"] + 30))
        self.assertNotIn("folders", machine["work"])

    def test_late_records_do_not_replace_the_newest(self):
        self.send("sample", sample(NOW - 5, filed=7))
        self.send("sample", sample(NOW - 500, filed=1))
        self.send("work", {**example("work.json"), "at": NOW - 5})
        self.send("work", {**example("work.json"), "at": NOW - 500})
        machine = self.machine()
        self.assertEqual((machine["sample"]["at"], machine["work"]["at"]), (NOW - 5, NOW - 5))

    def test_one_connection_takes_many_batches(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.running.door.server_port, timeout=10)
        self.addCleanup(connection.close)
        for at in (NOW - 30, NOW - 20):
            body = json.dumps({"machine": "hil", "records": entries("sample", [sample(at)])})
            connection.request("POST", "/ingest", body, {"Authorization": "Bearer token-of-hil"})
            answer = connection.getresponse()
            self.assertEqual(json.load(answer)["status"]["machines"][-1]["sample"]["at"], at)
        self.assertIsNotNone(connection.sock)


if __name__ == "__main__":
    unittest.main()
