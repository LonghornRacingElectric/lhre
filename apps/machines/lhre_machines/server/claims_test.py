"""Who has a computer that people sit at: claims from the site, and what its own token may do."""

import contextlib
import http.client
import io
import json
import threading
import unittest

from lhre_machines.server.for_tests import ABOUT, CONFIG, NOW, SITE, TOKENS, Running, entries, job, mark, sample

BEAM = {"name": "beam-machine", "role": "FEA and CFD", "takes_jobs": True, "yields": True}
ADA, BEN, DEE = "ada@example.org", "ben.ortiz@example.org", "dee@example.org"
PEOPLE = [{"id": "U1", "name": "Ada P.", "email": "Ada@Example.org"}, {"id": "U2", "name": "Ben Ortiz", "email": "Ben.Ortiz@example.org"},
          {"id": "U3", "name": "No Mail", "email": None}]


def people(*members):
    return {"schema": 1, "machine": "bot", "at": NOW, "people": list(members)}


class Claims(unittest.TestCase):
    def setUp(self):
        self.running = Running(self, config={"people": {"Ada@example.org": "Ada Park"}, "machine": [*CONFIG["machine"], BEAM]})

    def call(self, what, email=BEN, machine="beam-machine", body=b"{}", **headers):
        """(status, answer) of a POST as the site sends it. A header that is None is left out."""
        headers = {"Test_Email": email, "Content_Type": "application/json", "Origin": SITE, **headers}
        headers = {k.replace("_", "-"): v for k, v in headers.items() if v is not None}
        status, _, answer = self.running.ask(self.running.site, "POST", f"/api/v1/machines/{machine}/{what}", body, headers)
        return status, json.loads(answer)

    def mark(self):
        mark = next(m for m in self.running.get("/api/v1/now")[1]["machines"] if m["name"] == "beam-machine")["mark"]
        return mark["state"], mark["person"], mark["via"]

    def send(self, *marks, sender="bot"):
        self.running.send("mark", *marks, sender=sender)

    def test_a_claim_and_its_end(self):
        self.running.send("people", people(*PEOPLE), sender="bot")
        status, claimed = self.call("claim")
        self.assertEqual((status, claimed), (200, {
            "machine": "beam-machine", "state": "reserved", "person": "Ben Ortiz", "reason": None, "from_at": NOW,
            "until_at": None, "until_kind": "unknown", "job": None, "via": "site"}))
        self.assertEqual(self.mark(), ("reserved", "Ben Ortiz", "site"))
        self.running.clock.now += 600
        self.assertIn(claimed["person"], self.running.get("/api/v1/me", Test_Email=BEN)[1]["names"])
        self.assertEqual(self.call("release"), (200, claimed))
        self.assertEqual(self.mark(), ("open", None, "site"))
        marks = self.running.get("/api/v1/machines/beam-machine")[1]["marks"]
        self.assertEqual([(m["state"], m["from_at"], m["via"]) for m in marks], [("open", NOW + 600, "site"), ("reserved", NOW, "site")])

    def test_the_site_shows_a_claim_at_once(self):
        self.running.site.overview.seconds = 3600
        self.assertEqual(self.mark()[0], "open")
        self.call("claim")
        self.assertEqual(self.mark()[0], "reserved")
        self.call("release")
        self.assertEqual(self.mark()[0], "open")

    def test_a_claim_never_takes_the_computer_from_somebody(self):
        for other in (mark("beam-machine", "reserved", person="Dee Ito", via="slack"), mark("beam-machine", "closed", person="Dee Ito"),
                      mark("beam-machine", "exclusive", person="Dee Ito")):
            with self.subTest(other["state"]):
                self.running.clock.now += 10
                self.send({**other, "from_at": self.running.clock.now})
                for what in ("claim", "release"):
                    status, answer = self.call(what)
                    self.assertEqual(status, 409)
                self.assertEqual(self.mark()[:2], (other["state"], "Dee Ito"))
                status, answer = self.call("claim")
                self.assertEqual((status, answer["person"]), (409, "Dee Ito"))
                self.assertIn(answer["error"], ("Dee Ito has beam-machine", "Dee Ito closed beam-machine"))

    def test_our_own_jobs_and_a_paused_queue_keep_nobody_away(self):
        for other in (mark("beam-machine", "exclusive", person="Dee Ito", job="beam-machine-7"), mark("beam-machine", "paused", person="Dee Ito"),
                      mark("beam-machine", "reserved", person="Dee Ito", until_at=NOW, until_kind="declared")):
            with self.subTest(other["state"]):
                self.send({**other, "from_at": self.running.clock.now})
                self.running.clock.now += 10
                self.assertEqual(self.call("claim")[0], 200)
                self.assertEqual(self.mark()[:2], ("reserved", "ben.ortiz"))
                self.running.clock.now += 10

    def test_nobody_can_end_what_is_not_there(self):
        status, answer = self.call("release")
        self.assertEqual((status, answer["person"], answer["error"]), (409, None, "nobody has claimed beam-machine"))

    def test_a_second_claim_of_the_same_person_counts_again(self):
        self.call("claim")
        self.running.clock.now += 1800
        self.assertEqual(self.call("claim")[1]["from_at"], NOW + 1800)

    def test_a_person_is_the_same_under_each_name(self):
        """The config, Slack and a claim of two people can each write the name in another way."""
        self.running.send("people", people(*PEOPLE), sender="bot")
        for number, name in enumerate(("Ada P.", "Ada Park", "Dee Ito and Ada P.")):
            with self.subTest(name):
                self.running.clock.now = NOW + 100 * number
                self.send(mark("beam-machine", "reserved", person=name, from_at=self.running.clock.now, via="slack"))
                self.running.clock.now += 1
                self.assertEqual(self.call("claim", ADA)[1]["person"], name)
                self.assertEqual(self.call("claim", BEN)[0], 409)
                self.running.clock.now += 1
                self.assertEqual(self.call("release", ADA)[0], 200)

    def test_each_person_of_a_joint_claim_can_end_it(self):
        self.running.send("people", people(*PEOPLE), sender="bot")
        for number, email in enumerate((ADA, BEN)):
            self.running.clock.now = NOW + 100 * number
            self.send(mark("beam-machine", "reserved", person="Ada Park and Ben Ortiz", from_at=self.running.clock.now, via="slack"))
            self.running.clock.now += 1
            self.assertEqual(self.call("release", DEE)[0], 409)
            self.assertEqual(self.call("release", email)[0], 200)
            self.assertEqual(self.mark()[0], "open")

    def test_who_signed_in(self):
        def me(email):
            return self.running.get("/api/v1/me", Test_Email=email)[1]

        self.assertEqual(me(BEN), {"email": BEN, "person": None, "names": ["ben.ortiz"]})
        self.assertEqual(self.call("claim")[1]["person"], "ben.ortiz")
        self.call("release")
        self.running.send("people", people(*PEOPLE), sender="bot")
        self.assertEqual(me("BEN.Ortiz@Example.ORG")["person"], "Ben Ortiz")
        self.assertEqual(me(BEN)["names"], ["Ben Ortiz"])
        # The config wins over Slack, and a claim from Slack has the other name.
        self.assertEqual(me(ADA)["person"], "Ada Park")
        self.assertEqual(me(ADA.upper())["names"], ["Ada Park", "Ada P."])
        self.assertEqual(self.running.get("/api/v1/me")[1], {"email": None, "person": None, "names": []})
        self.assertEqual(self.call("claim", ADA)[1]["person"], "Ada Park")
        self.running.send("people", people(PEOPLE[1], {**PEOPLE[0], "name": "Ada Park"}), sender="bot")
        self.assertEqual(me(ADA)["names"], ["Ada Park"])
        # Only the last list counts.
        self.running.send("people", people(PEOPLE[0]), sender="bot")
        self.assertIsNone(me(BEN)["person"])

    def test_two_claims_at_the_same_moment_have_one_winner(self):
        found, start = [], threading.Barrier(8)

        def claim(n):
            start.wait()
            found.append(self.call("claim", f"person{n}@example.org")[0])

        threads = [threading.Thread(target=claim, args=(n,)) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(found), [200] + [409] * 7)

    def test_a_claim_wins_over_a_mark_from_a_clock_that_is_ahead(self):
        self.send(mark("beam-machine", "open", from_at=NOW + 200))
        self.assertGreater(self.call("claim")[1]["from_at"], NOW + 200)
        self.assertEqual(self.mark()[0], "reserved")

    def test_only_our_own_site_can_claim_for_a_member(self):
        for headers in ({"Origin": None}, {"Origin": "https://evil.example"}, {"Origin": "null"}, {"Origin": SITE + "/"}, {"Origin": SITE + ".evil.example"},
                        {"Origin": "http://jobs.example.org"}, {"Content_Type": None}, {"Content_Type": "text/plain"}, {"Content_Type": "text/plain; application/json"},
                        {"Content_Type": "application/x-www-form-urlencoded"}):
            with self.subTest(headers):
                self.assertIn(self.call("claim", **headers)[0], (400, 415))
        self.assertEqual(self.mark()[0], "open")
        self.assertEqual(self.call("claim", Content_Type="application/json; charset=utf-8")[0], 200)

    def test_who_cannot_claim_and_what_cannot_be_claimed(self):
        self.running.send("sample", sample(NOW))
        for machine in ("hil", "red-mesa", "nobody"):
            self.assertEqual(self.call("claim", machine=machine)[0], 404)
        self.assertEqual(self.call("take")[0], 404)
        # A program signs in without an email.
        self.assertEqual(self.call("claim", None)[0], 400)
        self.assertEqual(self.running.get("/api/v1/machines/beam-machine/claim")[0], 404)
        self.assertEqual(self.mark()[0], "open")

    def test_one_connection_takes_a_claim_and_the_next_question(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.running.site.server_port, timeout=10)
        self.addCleanup(connection.close)
        headers = {"Test-Email": BEN, "Content-Type": "application/json", "Origin": SITE}
        for method, path, body in (("POST", "machines/beam-machine/claim", "{}"), ("GET", "me", None), ("POST", "machines/beam-machine/release", "{}")):
            connection.request(method, "/api/v1/" + path, body, headers)
            answer = connection.getresponse()
            self.assertEqual((answer.status, answer.headers["Connection"]), (200, None))
            answer.read()

    def test_the_body_may_be_empty_and_at_most_one_kilobyte(self):
        self.assertEqual(self.call("claim", body=None)[0], 200)
        self.assertEqual(self.call("claim", body=b" " * 1024)[0], 200)
        self.assertEqual(self.call("claim", body=b" " * 1025)[0], 413)
        self.assertEqual(self.call("claim", body=b"0\r\n\r\n", Transfer_Encoding="chunked")[0], 411)

    def test_a_computer_with_people_can_mark_only_itself(self):
        self.send(mark("beam-machine", "reserved", person="Dee Ito", via="computer"), sender="beam-machine")
        self.assertEqual(self.mark(), ("reserved", "Dee Ito", "computer"))
        batch = {"machine": "beam-machine", "about": {**ABOUT, "yields": False}, "records": entries("mark", [mark("red-mesa"), mark("hil")])}
        self.assertEqual(self.running.post(batch, TOKENS["beam-machine"])[1]["refused"],
                         [f"record {n}: mark: beam-machine can mark only itself" for n in (0, 1)])

    def test_only_the_config_says_where_people_sit(self):
        """What a machine says about itself gives it nothing."""
        batch = {"machine": "hil", "about": {**ABOUT, "yields": True}, "want": ["people"], "records": []}
        answer = self.running.post(batch)[1]
        self.assertNotIn("people", answer)
        self.assertEqual({m["name"]: m["yields"] for m in answer["status"]["machines"]},
                         {"red-mesa": False, "bevo-orion": False, "beam-machine": True, "hil": False})
        self.assertEqual(self.call("claim", machine="hil")[0], 404)

    def test_the_card_gets_the_names_and_nobody_gets_an_email(self):
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            self.running.send("people", people(*PEOPLE), sender="bot")
            ask = {"machine": "beam-machine", "records": []}
            names = self.running.post({**ask, "want": ["people"]}, TOKENS["beam-machine"])[1]
            self.assertEqual(names["people"], [{"id": p["id"], "name": p["name"]} for p in PEOPLE])
            answers = [names, self.running.post(ask, TOKENS["beam-machine"])[1], self.call("claim"), self.running.get("/api/v1/machines/beam-machine"),
                       self.running.post({"machine": "bot", "records": [], "want": ["people"]}, TOKENS["bot"])[1]]
            self.assertTrue(all("people" not in answer for answer in (answers[1], answers[4])))
            # A wrong record must not put an email into the log either.
            for wrong in ([{"id": 5, "name": "x", "email": DEE}], [DEE], DEE, [{"id": "U1", "name": None, "email": DEE}], [{"id": "U1", "email": DEE}]):
                answers.append(self.running.post({"machine": "bot", "records": entries("people", [{**people(), "people": wrong}])}, TOKENS["bot"])[1])
                self.assertEqual(len(answers[-1]["refused"]), 1)
            self.assertEqual(self.running.get(f"/api/v1/jobs?limit=x&q={DEE}")[0], 400)
        for text in (json.dumps(answers), log.getvalue()):
            self.assertNotIn("@", text)
        self.assertIn("refused", log.getvalue())

    def test_only_the_bot_sends_people_and_a_thousand_fit(self):
        many = people(*({"id": f"U{n:09}", "name": f"Member Number {n}", "email": f"member.number.{n}@example.org"} for n in range(3000)))
        self.assertEqual(self.running.post({"machine": "hil", "records": entries("people", [{**many, "machine": "hil"}])})[1]["refused"],
                         ["record 0: people: only bot can send them"])
        self.assertEqual(self.running.post({"machine": "bot", "records": entries("people", [many])}, TOKENS["bot"], pack=bytes)[1]["refused"], [])
        self.assertEqual(len(self.running.store.people()), 3000)
        self.assertEqual(self.running.view.me("member.number.2999@example.org")["person"], "Member Number 2999")

    def load(self, minutes, **load):
        """A sample each minute for some time, until now."""
        for _ in range(minutes):
            self.running.clock.now += 60
            self.running.send("sample", sample(self.running.clock.now - 2, machine="beam-machine", **load), sender="beam-machine")
        status = self.running.get("/api/v1/now")[1]
        machine = next(m for m in status["machines"] if m["name"] == "beam-machine")
        return machine["free"]["text"], [item["text"] for item in status["attention"]]

    def test_work_of_people_is_no_unfiled_work(self):
        self.assertEqual(self.load(15, unfiled=40), ("unknown, somebody uses it", []))
        # An overnight simulation that ended is still use for 30 minutes.
        self.assertEqual(self.load(29, unfiled=1), ("unknown, somebody uses it", []))
        self.assertEqual(self.load(3, unfiled=1), ("now", []))

    def test_a_hand_on_the_mouse_is_use(self):
        self.assertEqual(self.load(1, idle_for=1799)[0], "unknown, somebody uses it")
        self.assertEqual(self.load(1, idle_for=1800)[0], "now")
        self.assertEqual(self.load(1, idle_for=None)[0], "now")
        self.send(mark("beam-machine", "reserved", person="Dee Ito", via="slack", from_at=self.running.clock.now))
        self.assertEqual(self.load(1, idle_for=5)[0], "when Dee Ito is off")

    def test_a_mark_without_a_way_shows_null(self):
        old = mark("beam-machine")
        del old["via"]
        self.send(old)
        machine = self.running.get("/api/v1/machines/beam-machine")[1]
        self.assertEqual((machine["mark"]["via"], machine["marks"][0]["via"]), (None, None))

    def test_a_job_that_gave_way_waits_again(self):
        again = job(7, machine="beam-machine", state="queued", started_at=None, notes=["gave_way"])
        self.running.send("job", {**again, "id": "beam-machine-7"}, sender="beam-machine")
        self.assertEqual(self.running.get("/api/v1/now")[1]["jobs"][0]["notes"], ["gave_way"])


if __name__ == "__main__":
    unittest.main()
