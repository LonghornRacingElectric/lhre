import email.message
import io
import json
import unittest
import urllib.error

from lhre_machines.server import outside
from lhre_machines.server.for_tests import NOW, Clock


def peer(name, online, seen="0001-01-01T00:00:00Z", host="localhost"):
    return {"DNSName": f"{name}.tail0000.ts.net.", "HostName": host, "Online": online, "LastSeen": seen}


class Tailnet(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        # The form of `tailscale status --json` of version 1.9x, without the fields that we do not read.
        self.status = {"Self": peer("telem-server", True), "Peer": {
            "key1": peer("hil", True, "2026-12-25T23:17:28.1Z"),
            "key2": peer("raspberrypi", False, "2026-12-08T22:04:06.1Z"),
            "key3": peer("raspberrypi-1", True, host="raspberrypi")}}
        self.tailnet = outside.Tailnet(lambda: json.dumps(self.status), self.clock)

    def test_who_is_online(self):
        self.assertEqual(self.tailnet.state("hil"), (None, None))
        self.tailnet.update()
        self.assertEqual(self.tailnet.state("telem-server"), (True, NOW))
        # LastSeen of a computer that is online can be days old.
        self.assertEqual(self.tailnet.state("hil"), (True, NOW))
        # Dec 8, 22:04:06 UTC.
        self.assertEqual(self.tailnet.state("raspberrypi"), (False, 1796767446.1))
        self.assertEqual(self.tailnet.state("nobody"), (None, None))

    def test_a_broken_answer_keeps_the_last_one_for_five_minutes(self):
        self.tailnet.update()
        for bad in ("", "{}", OSError("no tailscale")):
            def ask(bad=bad):
                if isinstance(bad, OSError):
                    raise bad
                return bad
            self.tailnet.ask = ask
            self.clock.now += 60
            self.tailnet.update()
            self.assertEqual(self.tailnet.state("hil"), (True, NOW))
        self.clock.now = NOW + 301
        self.assertEqual(self.tailnet.state("hil"), (None, None))

    def test_a_tailnet_without_others(self):
        self.status["Peer"] = None
        self.tailnet.update()
        self.assertEqual(self.tailnet.state("telem-server"), (True, NOW))


def run(branch, event, status, title, conclusion=None, pulls=(), actor="ada-gh", at="2026-12-28T18:00:00Z"):
    return {"name": "CI", "head_branch": branch, "event": event, "status": status, "conclusion": conclusion, "display_title": title,
            "pull_requests": [{"number": n} for n in pulls], "actor": {"login": actor}, "triggering_actor": {"login": actor},
            "run_started_at": at, "updated_at": "2026-12-28T18:30:00Z", "html_url": "https://github.com/x/actions/runs/1"}


RUNS = [
    run("ada/locks", "pull_request", "in_progress", "Repair the locks", pulls=[793]),
    run("gh-readonly-queue/main/pr-793-d290324d", "merge_group", "queued", "CI"),
    run("fork-branch", "pull_request", "waiting", "From a fork", actor="cam-gh"),
    run("main", "schedule", "completed", "CI", "failure"),
    run("main", "push", "in_progress", "Newest on main"),
    run("main", "push", "completed", "Fix the units (#790)", "success"),
    run("main", "push", "completed", "Older", "failure"),
]


class Answer(io.BytesIO):
    headers = {"ETag": 'W/"1"'}


class Ci(unittest.TestCase):
    def setUp(self):
        self.clock, self.asked, self.answers = Clock(), [], []
        self.ci = outside.Ci({"ada-gh": "Ada Park"}, self.open, self.clock)

    def open(self, request, timeout):
        self.asked.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, int):
            headers = email.message.Message()
            headers["X-RateLimit-Reset"] = str(NOW + 1000)
            raise urllib.error.HTTPError(request.full_url, answer, "no", headers, None)
        if isinstance(answer, Exception):
            raise answer
        return Answer(json.dumps({"workflow_runs": answer}).encode())

    def test_runs_that_go_and_wait_and_the_last_result_on_main(self):
        self.assertIsNone(self.ci.state()["at"])
        self.answers = [RUNS]
        self.ci.update()
        state = self.ci.state()
        self.assertEqual([(r["ref"], r["title"], r["actor"]) for r in state["running"]],
                         [("#793", "Repair the locks", "Ada Park"), ("main", "Newest on main", "Ada Park")])
        # The run in the merge queue has the title of its pull request.
        self.assertEqual([(r["ref"], r["title"], r["actor"]) for r in state["queued"]],
                         [("#793", "Repair the locks", "Ada Park"), ("fork-branch", "From a fork", "cam-gh")])
        self.assertEqual(state["running"][0]["started_at"], 1798480800)
        self.assertEqual((state["waiting"], state["at"]), (2, NOW))
        self.assertEqual((state["last"]["conclusion"], state["last"]["title"], state["last"]["at"]),
                         ("success", "Fix the units (#790)", 1798482600))

    def test_the_last_result_on_main_stays_when_other_runs_push_it_out(self):
        self.answers = [RUNS, RUNS[:1]]
        self.ci.update()
        self.ci.update()
        self.assertEqual(self.ci.state()["last"]["title"], "Fix the units (#790)")

    def test_an_unchanged_answer_costs_no_body(self):
        self.answers = [RUNS, 304]
        self.ci.update()
        before = self.ci.state()
        self.clock.now += 120
        self.ci.update()
        self.assertEqual(self.asked[1].get_header("If-none-match"), 'W/"1"')
        self.assertEqual(self.ci.state(), {**before, "at": NOW + 120})

    def test_a_fault_keeps_the_last_answer_and_its_age(self):
        self.answers = [RUNS, 500, OSError("down"), [{}]]
        self.ci.update()
        before = self.ci.state()
        for _ in range(3):
            self.clock.now += 120
            self.ci.update()
        self.assertEqual(self.ci.state(), before)

    def test_it_waits_when_the_calls_of_the_hour_are_gone(self):
        self.answers = [403, RUNS]
        self.ci.update()
        self.clock.now = NOW + 999
        self.ci.update()
        self.assertEqual(len(self.asked), 1)
        self.clock.now = NOW + 1000
        self.ci.update()
        self.assertEqual(len(self.ci.state()["running"]), 2)

    def test_one_call_each_two_minutes_stays_under_the_limit_of_github(self):
        self.assertLessEqual(3600 / outside.CI_EVERY, 30)


if __name__ == "__main__":
    unittest.main()
