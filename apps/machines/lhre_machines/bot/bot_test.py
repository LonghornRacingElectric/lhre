import json
import pathlib
import unittest

from lhre_machines.bot import beam, jobs_log

NOW_FILE = pathlib.Path(__file__).parents[2] / "testdata" / "now.json"
STATUS = json.loads(NOW_FILE.read_text(encoding="utf-8"))
NOW = STATUS["at"]  # Dec 28, 12:44 PM in Austin.
SITE = "https://machines.example"


def job(number, **changes):
    found = next(j for j in STATUS["jobs"] if j["id"] == f"hil-{number}")
    return {**json.loads(json.dumps(found)), **changes}


class Channel:
    """Slack, as the bot sees it: the messages by time, and the replies."""

    def __init__(self):
        self.messages, self.replies = {}, []

    def __call__(self, method, **args):
        if method == "chat.update":
            self.messages[args["ts"]] = self.shown(args)
            return {}
        if "thread_ts" in args:
            self.replies.append((self.shown(args), args["reply_broadcast"]))
            return {}
        ts = str(len(self.messages) + 1)
        self.messages[ts] = self.shown(args)
        return {"ts": ts}

    @staticmethod
    def shown(args):
        """What a person sees: the text, and below it the colored part with its fields."""
        parts = [[a["title"], *(f"{f['title']}: {f['value']}" for f in a["fields"])] for a in args.get("attachments", [])]
        return "\n".join([args["text"], *(" | ".join(part) for part in parts)])


class JobsLog(unittest.TestCase):
    def setUp(self):
        self.slack, self.memory = Channel(), {"since": 0}

    def sync(self, *jobs, now=NOW):
        jobs_log.sync(jobs, self.memory, now, SITE, self.slack, "C1", {"Ada Park": "U1"})

    PR = "https://github.com/LonghornRacingElectric/lhre/issues"

    def test_a_running_job_has_the_form_of_a_message_of_github(self):
        self.sync(job(430))
        self.assertEqual(list(self.slack.messages.values()), [
            "Job on hil by Ada Park (dds)\nhil-430 Crash and pause cases with the new repair, #793"
            " | Status: In progress | ETA: 12:59 PM - 1:18 PM | Runs: 8/20 | Resources: 34 CPU, 37 GB, GPU"
            f" | Commit: <https://github.com/LonghornRacingElectric/lhre/commit/3e79a24b|`3e79a24b`> | Refs: <{self.PR}/793|#793>"])
        part = jobs_log.message(job(430), NOW, SITE)["attachments"][0]
        self.assertEqual((part["title_link"], part["footer"], part["ts"]), (f"{SITE}/j/hil-430", f"<{SITE}/m/hil|hil>", job(430)["started_at"]))

    def test_a_job_has_one_message_through_its_life(self):
        units = job(430)["units"]
        self.sync(job(430, state="queued", started_at=None, reason="after hil-428", units=None))
        self.assertIn(f"Status: Queued | Waiting on: <{SITE}/j/hil-428|hil-428> | Resources", self.slack.messages["1"])
        self.sync(job(430))
        self.sync(job(430, state="finished", ended_at=NOW + 1320, units={**units, "done": 20}), now=NOW + 1400)
        self.assertEqual(len(self.slack.messages), 1)
        self.assertIn("Status: Completed | Duration: 49m | Runs: 20/20 | Commit", self.slack.messages["1"])
        self.assertEqual(self.slack.replies, [])

    def test_colors_say_the_state(self):
        color = lambda **changes: jobs_log.message(job(430, **changes), NOW, SITE)["attachments"][0]["color"]  # noqa: E731
        done = {"state": "finished", "ended_at": NOW, "units": {"total": 20, "done": 20, "failed": 0}}
        self.assertEqual([color(), color(**done), color(**{**done, "units": {"total": 20, "done": 20, "failed": 1}}), color(state="failed"), color(state="queued", reason=None)],
                         [jobs_log.YELLOW, jobs_log.GREEN, jobs_log.ORANGE, jobs_log.RED, jobs_log.GREY])

    def test_what_a_job_waits_on(self):
        link = lambda *names: ", ".join(f"<{SITE}/j/{name}|{name}>" for name in names)  # noqa: E731
        for reason, shown in (("needs 34 threads, 12 are free beside hil-429 and jet-sone-2", link("hil-429", "jet-sone-2")), ("in line after hil-7", link("hil-7")),
                              ("needs hil alone, after hil-7 and hil-8", link("hil-7", "hil-8")), ("somebody is at beam-machine", "active user"),
                              ("beam-machine asks if somebody still uses it", "active user"), ("closed by Ada Park: <x>", "closed by Ada Park: &lt;x&gt;")):
            self.assertEqual(jobs_log.waits_on(reason, SITE), shown)

    def test_progress_changes_the_message_at_most_once_a_minute(self):
        units = job(430)["units"]
        self.sync(job(430))
        self.sync(job(430, units={**units, "done": 9}), now=NOW + 30)
        self.assertIn("8/20", self.slack.messages["1"])
        self.sync(job(430, units={**units, "done": 10}), now=NOW + 60)
        self.assertIn("10/20", self.slack.messages["1"])

    def test_a_new_state_shows_at_once(self):
        self.sync(job(430))
        self.sync(job(430, state="paused", reason="GPU demo"), now=NOW + 5)
        self.assertIn("Status: Paused | ETA: 12:59 PM - 1:18 PM | Reason: GPU demo", self.slack.messages["1"])

    def test_a_failure_is_loud_once_and_calls_its_person(self):
        self.sync(job(423))
        self.sync(job(423), now=NOW + 100)
        [(text, loud)] = self.slack.replies
        self.assertTrue(loud)
        self.assertTrue(text.startswith("Job failed on hil by <@U1>\nhil-423 "), text)
        self.assertIn("Step: `scoring` | Exit code: `125` | Runs: 36/36, 23 failed | Duration: 2h 7m", text)

    def test_why_a_job_ended(self):
        for reason, shown in (("exit 2", [("Exit code", "`2`")]), ("killed by SIGKILL", [("Signal", "`SIGKILL`")]), ("hil restarted", [("Error", "Machine rebooted")]),
                              ("memory ran out, and the system ended 1 of its processes", [("Error", "Out of memory")]), (None, []), ("a <b>", [("Error", "a &lt;b&gt;")])):
            self.assertEqual(jobs_log.error(job(423, reason=reason)), shown)

    def test_failed_runs_of_a_completed_job_are_in_its_message_only(self):
        self.sync(job(427))
        self.assertIn("Runs: 20/20, 1 failed", self.slack.messages["1"])
        self.assertEqual(self.slack.replies, [])

    def test_a_stop_is_loud_only_when_somebody_else_did_it(self):
        stop = {"at": NOW, "what": "stop", "reason": "wrong seed"}
        self.sync(job(430, state="stopped", ended_at=NOW, actions=[{**stop, "person": "Ben Ortiz"}]))
        self.sync(job(429, state="stopped", ended_at=NOW, actions=[{**stop, "person": "Ada Park"}]))
        (first, loud), quiet = self.slack.replies
        self.assertTrue(loud and first.startswith("Job cancelled on hil by Ben Ortiz, cc <@U1>\nhil-430 "))
        self.assertIn(" | Reason: wrong seed | Duration: 27m", first)
        self.assertEqual(quiet, ("Job cancelled on hil by Ada Park: wrong seed", False))

    def test_a_job_past_its_end_calls_its_person_once(self):
        self.sync(job(430))
        for later in (100, 200):
            self.sync(job(430, notes=["past_end"]), now=NOW + later)
        [(text, loud)] = self.slack.replies
        self.assertTrue(loud and text.startswith("Job overdue on hil by <@U1>\nhil-430 "))
        self.assertIn("Expected end: 1:18 PM | Elapsed: 28m 40s", text)

    def test_jobs_from_before_the_bot_are_not_posted(self):
        self.memory["since"] = NOW
        self.sync(job(427))
        self.assertEqual(self.slack.messages, {})

    def test_a_strange_job_does_not_hide_the_others(self):
        for strange in ({"actions": None}, {"end": {"kind": "declared", "low": 1e18, "high": 1e18}}, {"units": 5},
                        {"refs": None}, {"actions": [{}]}):
            with self.subTest(strange):
                self.setUp()
                self.sync(job(430, **strange), job(429), now=NOW)
                self.assertIn("hil-429", "".join(self.slack.messages.values()))

    def test_many_jobs_come_in_rounds(self):
        jobs = [{**job(430), "id": f"hil-{n}"} for n in range(500, 520)]
        for posted in (8, 16, 20, 20):
            self.sync(*jobs)
            self.assertEqual(len(self.slack.messages), posted)

    def test_the_bot_remembers_other_things_too(self):
        self.memory["beam"] = {"state": "open", "person": None, "from_at": None}
        self.sync(job(430))
        self.assertEqual(len(self.slack.messages), 1)

    def test_durations(self):
        for seconds, text in ((0, "0s"), (59, "59s"), (60, "1m"), (3599, "59m 59s"), (7260, "2h 1m"), (187200, "2d 4h"), (86400, "1d"), (-5, "0s")):
            self.assertEqual(jobs_log.duration(seconds), text)

    def test_a_long_title_is_cut(self):
        self.sync(job(430, title="x" * 50_000))
        self.assertLess(len(self.slack.messages["1"]), 1000)

    def test_text_of_a_job_cannot_call_the_channel(self):
        body = json.dumps(jobs_log.message(job(430, title="<!channel> & <@U2>"), NOW, SITE))
        self.assertNotIn("<!channel>", body)
        self.assertNotIn("<@U2>", body)
        self.assertIn("&lt;!channel&gt; &amp;", body)

    def test_declared_ends(self):
        end = {"kind": "approximate", "low": NOW + 86400, "high": NOW + 86400, "basis": None}
        self.assertEqual(jobs_log.eta(end, NOW), "~Dec 29, 12:44 PM")
        self.assertEqual(jobs_log.eta({**end, "kind": "declared"}, NOW), "Dec 29, 12:44 PM")
        self.assertEqual(jobs_log.eta({**end, "kind": "indefinite"}, NOW), "none")
        self.assertIsNone(jobs_log.eta({**end, "kind": "unknown", "low": None}, NOW))


class Beam(unittest.TestCase):
    def word(self, *texts):
        """The last word after these messages, the oldest first, one each 100 s."""
        return beam.last_word([{"text": t, "ts": str(100 * i)} for i, t in enumerate(texts, 1)][::-1])

    def test_the_ways_that_people_claim(self):
        for text in ("<@U0AB|Dee Ito> on", "<@U0AB> ON", "On <@U0AB>", "<@U0AB>", "<@U0AB> on!"):
            with self.subTest(text):
                self.assertEqual(self.word(text), {"users": ["U0AB"], "at": 100})

    def test_talk_is_not_a_claim(self):
        for text in ("Is anyone on beam right now?", "yo PLEASE", "<@U0AB> are you on", "thanks <@U0AB>"):
            with self.subTest(text):
                self.assertIsNone(self.word(text))

    def test_talk_after_a_claim_does_not_end_it_but_off_does(self):
        self.assertEqual(self.word("<@U1> on", "anyone on?"), {"users": ["U1"], "at": 100})
        for text in ("off. for future reference, just ask", "<@U1> off", "Off!"):
            with self.subTest(text):
                self.assertEqual(self.word("<@U1> on", text), {"users": [], "at": 200})

    def test_the_last_claim_wins(self):
        self.assertEqual(self.word("<@U1> on", "<@U2> on")["users"], ["U2"])
        self.assertEqual(self.word("<@U1> <@U2> on")["users"], ["U1", "U2"])

    def test_our_own_messages_are_not_claims(self):
        ours, theirs = {"text": "<@U2> on", "ts": "9", "bot_id": "B1"}, {"text": "<@U1> on", "ts": "5"}
        self.assertEqual(beam.last_word([ours, theirs])["users"], ["U1"])

    def test_a_machine_that_was_left(self):
        hour = 3600
        self.assertFalse(beam.left(0, 30 * hour, None, None))  # Busy, or nobody knows.
        self.assertFalse(beam.left(0, 2.9 * hour, 0, None))
        self.assertTrue(beam.left(0, 3 * hour, 0, None))
        self.assertFalse(beam.left(5 * hour, 7 * hour, 0, None))  # Quiet before the claim does not count.
        self.assertTrue(beam.left(0, hour, 0, hour))
        self.assertFalse(beam.left(0, 2 * hour, 0, 60))  # Somebody types.

    def marks(self, word, quiet_since=None, now=900, **mark):
        machine = {"name": "beam-machine", "sample": None,
                   "mark": {"state": "open", "person": None, "from_at": None, "via": None, "job": None, **mark}}
        return [(m["state"], m["person"], m["from_at"], m["via"])
                for m in beam.marks(machine, word, "Dee Ito", quiet_since, now)]

    ON, OFF = {"users": ["U1"], "at": 500}, {"users": [], "at": 500}

    def test_a_claim_and_an_off_become_marks_once(self):
        reserved = {"state": "reserved", "person": "Dee Ito", "via": "slack"}
        self.assertEqual(self.marks(self.ON), [("reserved", "Dee Ito", 500, "slack")])
        self.assertEqual(self.marks(self.ON, **reserved, from_at=500), [])
        self.assertEqual(self.marks(self.OFF, **reserved, from_at=400), [("open", None, 500, "slack")])
        self.assertEqual(self.marks(self.OFF, state="open", from_at=500), [])
        self.assertEqual(self.marks(self.OFF), [])
        self.assertEqual(self.marks(None), [])

    def test_the_newest_word_wins_between_slack_and_the_computer(self):
        card = {"state": "reserved", "person": "Ada Park", "via": "computer"}
        self.assertEqual(self.marks(self.ON, **card, from_at=600), [])
        self.assertEqual(self.marks(self.OFF, **card, from_at=600), [])
        self.assertEqual(self.marks(self.ON, **card, from_at=400), [("reserved", "Dee Ito", 500, "slack")])
        self.assertEqual(self.marks(self.ON, state="open", via="timeout", from_at=600), [])

    def test_a_claim_does_not_open_a_closed_machine(self):
        for state in ("closed", "exclusive", "paused"):
            with self.subTest(state):
                self.assertEqual(self.marks(self.ON, state=state, from_at=400), [])
                self.assertEqual(self.marks(self.OFF, state=state, from_at=400), [])

    def test_an_exclusive_job_gives_way_to_a_claim(self):
        job = {"state": "exclusive", "job": "beam-machine-12", "person": "Ben Ortiz", "from_at": 400}
        self.assertEqual(self.marks(self.ON, **job), [("reserved", "Dee Ito", 500, "slack")])
        self.assertEqual(self.marks(self.OFF, **job), [])

    def test_only_a_claim_from_slack_times_out_here(self):
        now, claim = 4 * 3600, {"state": "reserved", "person": "Dee Ito", "from_at": 500}
        self.assertEqual(self.marks(self.ON, 0, now, **claim, via="slack"), [("open", None, now, "timeout")])
        self.assertEqual(self.marks(self.ON, 0, now, **claim, via="computer"), [])
        self.assertEqual(self.marks(self.ON, None, now, **claim, via="slack"), [])

    def test_off_stands_in_the_thread_of_the_claim(self):
        """Nearly all people write it there. So it is not in the history of the channel."""
        def says(at, text, **more):
            return {"ts": str(at), "text": text, **more}
        old, story, new, ours = says(1, "<@U1> on", reply_count=1), says(2, "<@U2> who broke the mouse?"), says(3, "<@U3|Sam> ON", reply_count=2), says(4, "<@U1> on", bot_id="B1")
        self.assertEqual(beam.claim_of([story, new, story, old]), new)
        self.assertEqual(beam.claim_of([ours, new, old]), ours)  # Somebody can answer `off` to our message too.
        self.assertIsNone(beam.claim_of([story]))
        self.assertEqual(beam.last_word([says(6, "off"), says(5, "ETA 11 AM"), new, old]), {"users": [], "at": 6.0})

    def test_a_short_answer_in_the_thread_counts_for_the_person_of_the_claim(self):
        """`on again` from the account of the computer did not count once, and the site said that it was free."""
        def says(at, text, user="BEAM", **more):
            return {"ts": str(at), "text": text, "user": user, "thread_ts": "1", **more}
        claim = says(1, "<@U1> on", reply_count=3)
        last = lambda *answers, first=claim: beam.last_word([*reversed(answers), first], "BEAM", first)["users"]  # noqa: E731
        for text in ("on again", "On", "back on!", "on  again."):
            with self.subTest(text):
                self.assertEqual(last(says(2, "off"), says(3, text)), ["U1"])
        for text in ("off", "done", "Out.", "off but running a sim on 60 cores"):
            with self.subTest(text):
                self.assertEqual(last(says(2, text)), [])
        for text in ("on christmas eve is crazy", "u still on?", "done with the mesh?", "not done", "out of paper"):
            with self.subTest(text):
                self.assertEqual(last(says(2, "off"), says(3, text)), [])
                self.assertEqual(last(says(3, text)), ["U1"])
        self.assertEqual(last(says(2, "off"), says(3, "on again", user="U1")), ["U1"])
        self.assertEqual(last(says(2, "off"), says(3, "on", user="U2")), ["U2"])  # Somebody else, from their own account.
        self.assertEqual(last(says(2, "off"), says(3, "<@U2> on")), ["U2"])
        ours = says(1, "<@U3> on", bot_id="B1", user="BOT")  # a claim from the card, which we wrote
        self.assertEqual(last(says(2, "off"), says(3, "on again"), first=ours), ["U3"])

    def test_on_without_a_name_counts_from_an_own_account_only(self):
        own, shared = {"ts": "5", "text": "on", "user": "U1"}, {"ts": "6", "text": "on", "user": "BEAM"}
        self.assertEqual(beam.claim_of([shared, own], "BEAM"), own)
        self.assertEqual(beam.last_word([shared, own], "BEAM", own), {"users": ["U1"], "at": 5.0})
        self.assertIsNone(beam.last_word([{"ts": "7", "text": "done", "user": "U1"}], "BEAM"))  # not in the thread of a claim

    def test_no_claim_ends_in_silence(self):
        """It did once, and the person did not know it. Somebody else then took the computer with their work open."""
        machine = {"name": "beam-machine", "sample": None, "mark": {"state": "reserved", "person": "Dee Ito", "from_at": 500, "via": "slack", "job": None}}
        self.assertEqual(beam.marks(machine, self.ON, "Dee Ito", 0, 4 * 3600, posts=False), [])
        self.assertEqual(len(beam.marks(machine, self.OFF | {"at": 900}, "Dee Ito", 0, 4 * 3600, posts=False)), 1)

    def post(self, last, **mark):
        mention = beam.mentions([{"id": "U1", "name": "Dee Ito"}, {"id": "U2", "name": "Sam Lee"}, {"id": "U3", "name": "Sam Lee"}])
        return beam.post({"state": "open", "person": None, "from_at": 900, "via": None, **mark}, last, mention)

    def test_the_channel_hears_what_was_said_elsewhere(self):
        free, dee = {"state": "open", "person": None, "from_at": 500}, {"state": "reserved", "person": "Dee Ito", "from_at": 500}
        for via in ("computer", "site"):
            self.assertEqual(self.post(free, state="reserved", person="Dee Ito", via=via), "<@U1> on")
            self.assertEqual(self.post(dee, via=via), "off")
        self.assertEqual(self.post(dee, via="timeout"), "off (timed out)")

    def test_the_channel_hears_nothing_twice(self):
        dee = {"state": "reserved", "person": "Dee Ito", "from_at": 500}
        self.assertIsNone(self.post(dee, via="slack"))
        self.assertIsNone(self.post(dee, **dee, via="computer"))
        self.assertIsNone(self.post(None, state="reserved", person="Dee Ito", via="computer"))  # The bot is new.
        self.assertIsNone(self.post({**dee, "state": "open", "person": None}, via="timeout"))  # Nobody had it.

    def test_a_typed_name_calls_nobody(self):
        free = {"state": "open", "person": None, "from_at": 500}
        for name, shown in (("Sam Lee", "Sam Lee"), ("<!channel>", "&lt;!channel&gt;"), ("<@U1>", "&lt;@U1&gt;")):
            with self.subTest(name):
                self.assertEqual(self.post(free, state="reserved", person=name, via="computer"), f"{shown} on")

    def test_members_are_people(self):
        user = {"id": "U1", "name": "dee", "deleted": False, "is_bot": False, "profile": {"real_name": "Dee Ito", "email": "d@x.org"}}
        users = [user, {**user, "id": "U2", "deleted": True}, {**user, "id": "U3", "is_bot": True},
                 {**user, "id": "USLACKBOT"}, {**user, "id": "U4", "profile": {"real_name": ""}}]
        self.assertEqual(beam.members({"members": users}), [{"id": "U1", "name": "Dee Ito", "email": "d@x.org"},
                                                            {"id": "U4", "name": "dee", "email": None}])


if __name__ == "__main__":
    unittest.main()
