"""How a machine joins and leaves on the server, while the server runs."""

import contextlib
import io
import unittest

from lhre_machines import contract
from lhre_machines.server import store
from lhre_machines.server.__main__ import main
from lhre_machines.server.for_tests import ABOUT, CONFIG, NOW, TOKENS, Running, entries, job, mark, sample

TOKEN, SECOND = "new-token-of-red-mesa", "second-token-of-red-mesa"
BEAM = {**CONFIG, "machine": [*CONFIG["machine"], {"name": "beam-machine", "yields": True}]}


def leave(machine="hil", **fields):
    return {"schema": 1, "machine": machine, "at": NOW - 5, "person": "Ada Park", "why": "back to its owner", **fields}


class Case(unittest.TestCase):
    def setUp(self):
        self.running = Running(self, config=BEAM)
        self.post, self.get = self.running.post, self.running.get
        self.config = self.running.path.with_name("server.toml")
        self.config.write_text(f"ingest = '192.0.2.10:8092'\ndatabase = '{self.running.path.as_posix()}'\n[tokens]\n"
                               + "".join(f'{name} = "{token}"\n' for name, token in TOKENS.items()), encoding="utf-8")

    def command(self, *words):
        """What `python -m lhre_machines.server` prints. It has a connection of its own, as another process has."""
        with contextlib.redirect_stdout(io.StringIO()) as said:
            main([*words, "--config", str(self.config)])
        return said.getvalue()

    def refused(self, text, *words):
        before = self.running.store.read("SELECT * FROM token")
        with self.assertRaisesRegex(SystemExit, text):
            self.command(*words)
        self.assertEqual(self.running.store.read("SELECT * FROM token"), before)

    def join(self, name="red-mesa", token=TOKEN):
        return self.command("add", name, store.hash_of(token))

    def send(self, records, machine="hil", token=None):
        """(status, what the server refused)"""
        status, answer = self.post({"machine": machine, "about": ABOUT, "records": records}, token or TOKENS[machine])
        return status, answer.get("refused")

    def names(self):
        """The machines on each page of the site."""
        found = [[m["name"] for m in self.get(path)[1]["machines"]] for path in ("/api/v1/now", "/api/v1/use", f"/api/v1/timeline?from={NOW - 3600}")]
        self.assertEqual(found, [found[0]] * 3)
        return found[0]


class Join(Case):
    def test_a_new_machine_can_send_at_once(self):
        batch = entries("sample", [sample(NOW - 5, machine="blue-hill")])
        self.assertEqual(self.send(batch, "blue-hill", TOKEN)[0], 401)
        self.assertEqual(self.join("blue-hill"), "server http://192.0.2.10:8092\nlast-number 0\n")
        self.assertEqual(self.send(batch, "blue-hill", TOKEN), (200, []))
        self.assertIn("blue-hill", self.names())
        # And others can close it, as each machine.
        self.assertEqual(self.send(entries("mark", [mark("blue-hill")])), (200, []))
        self.assertEqual(self.get("/api/v1/machines/blue-hill")[1]["mark"]["state"], "closed")

    def test_the_token_itself_is_nowhere_on_the_server(self):
        self.join()
        self.assertEqual(self.running.store.read("SELECT sha256, name, ended_at FROM token"), [(store.hash_of(TOKEN), "red-mesa", None)])
        self.assertEqual(self.send([], "red-mesa", store.hash_of(TOKEN))[0], 401)  # What the table has opens nothing.

    def test_the_same_token_again_changes_nothing(self):
        for name, token in (("red-mesa", TOKEN), ("hil", TOKENS["hil"])):
            self.join(name, token)
            rows = self.running.store.read("SELECT * FROM token")
            self.join(name, token)
            self.assertEqual(self.running.store.read("SELECT * FROM token"), rows)
            self.assertEqual(self.send([], name, token)[0], 200)
        self.assertEqual([name for _, name, *_ in rows], ["red-mesa"])  # The one of [tokens] needs no row.

    def test_nobody_takes_the_name_or_the_token_of_another_machine(self):
        self.join()
        self.refused("red-mesa has another token.*end red-mesa", "add", "red-mesa", store.hash_of(SECOND))
        self.refused("hil has another token", "add", "hil", store.hash_of(SECOND))
        self.refused("belongs to red-mesa", "add", "blue-hill", store.hash_of(TOKEN))
        self.refused("belongs to hil", "add", "blue-hill", store.hash_of(TOKENS["hil"]))

    def test_an_empty_token_opens_nothing(self):
        for wrong in ("", "abc", "G" * 64, TOKEN, store.hash_of(""), store.hash_of(TOKEN).upper()):
            self.refused("not the SHA-256", "add", "red-mesa", wrong)
        self.assertEqual(self.running.ask(self.running.door, "POST", "/ingest", b"{}", {"Authorization": "Bearer "})[0], 401)

    def test_names_that_mean_something_else(self):
        for name in ("any", "bot", "hil-4", "a b", "../x", "-x", "", "x" * 64, "x\n", "$(id)", "h\u00eel"):
            with self.subTest(name), self.assertRaises(contract.Invalid):
                contract.check_name(name)
        self.refused("another meaning|something else", "add", "bot", store.hash_of(TOKEN))
        for name in ("hil", "jet-sone", "telem-server", "rack2", "x" * 63):
            contract.check_name(name)

    def test_the_command_goes_only_beside_a_server_of_the_same_version(self):
        self.running.store.writer.execute("PRAGMA user_version = 3")
        self.refused("has version 3 .*Deploy the server first", "add", "red-mesa", store.hash_of(TOKEN))
        self.running.store.writer.execute("PRAGMA user_version = 4")
        text = self.config.read_text(encoding="utf-8")
        self.config.write_text(text.replace("192.0.2.10", "0.0.0.0"), encoding="utf-8")
        self.refused("tailnet address", "add", "red-mesa", store.hash_of(TOKEN))
        self.config.write_text(text.replace("machines.sqlite", "nothing.sqlite"), encoding="utf-8")
        self.refused("Start the server first", "end", "hil")
        self.assertFalse(self.running.path.with_name("nothing.sqlite").exists())


class Leave(Case):
    def setUp(self):
        super().setUp()
        self.join()
        for name, token in (("red-mesa", TOKEN), ("hil", None)):
            records = [*entries("sample", [sample(NOW - 5, machine=name)]), *entries("mark", [mark(name, from_at=NOW - 30)]),
                       *entries("job", [{**job(state="stopped", ended_at=NOW - 10), "id": f"{name}-7", "machine": name}])]
            self.assertEqual(self.send(records, name, token), (200, []))

    def test_it_is_off_the_site_and_its_jobs_stay(self):
        for name, token in (("red-mesa", TOKEN), ("hil", TOKENS["hil"])):  # one of the table, and one of [tokens]
            with self.subTest(name):
                self.assertIn(name, self.names())
                batch = entries("leave", [leave(name)]) + entries("sample", [sample(NOW - 2, machine=name)])
                status, answer = self.post({"machine": name, "about": ABOUT, "records": batch}, token)
                self.assertEqual((status, answer["refused"]), (200, []))
                self.assertNotIn(name, [m["name"] for m in answer["status"]["machines"]])
                self.assertNotIn(name, self.names())
                self.assertEqual(self.get(f"/api/v1/machines/{name}")[0], 404)
                self.assertEqual([j["id"] for j in self.get(f"/api/v1/jobs?machine={name}")[1]["jobs"]], [f"{name}-7"])
                self.assertEqual(self.get(f"/api/v1/jobs/{name}-7")[1]["state"], "stopped")
                # The bot reads the end of its last jobs from here.
                self.assertIn(f"{name}-7", [j["id"] for j in self.get("/api/v1/now")[1]["jobs"]])
                self.assertEqual(self.send([], name, token)[0], 401)
        self.assertEqual(self.send([], "jet-sone"), (200, []))

    def test_the_token_in_the_config_stays_dead_after_a_restart(self):
        self.send(entries("leave", [leave()]))
        again = store.Store(self.running.path, TOKENS)
        self.addCleanup(again.close)
        self.assertIsNone(again.sender(TOKENS["hil"]))
        self.assertEqual(again.sender(TOKENS["jet-sone"]), "jet-sone")
        self.assertEqual(again.members(), {"hil": False, "red-mesa": True, "jet-sone": True, "bot": True, "beam-machine": True})

    def test_no_machine_can_make_another_one_leave(self):
        for sender in ("jet-sone", "beam-machine", "bot"):
            self.send([], sender)
        before = self.names()
        for machine, sender in (("red-mesa", "hil"), ("hil", "jet-sone"), ("beam-machine", "beam-machine"), ("bot", "bot"), ("hil", "bot")):
            with self.subTest(machine=machine, sender=sender):
                status, refused = self.send(entries("leave", [leave(machine)]), sender)
                self.assertEqual((status, len(refused)), (200, 1))
                self.assertEqual(self.send([], sender)[0], 200)
        self.assertEqual(self.names(), before)

    def test_nobody_can_mark_it_any_more(self):
        self.send(entries("leave", [leave("red-mesa")]), "red-mesa", TOKEN)
        self.assertEqual(self.send(entries("mark", [mark("red-mesa")]))[1], ["record 0: mark: no machine has the name 'red-mesa'"])

    def test_a_wrong_clock_or_a_strange_text_does_not_keep_it_here(self):
        for fields in ({"at": NOW + 9 * 86400}, {"at": "now"}, {"person": ["x"]}, {"why": None}, {"why": "x" * 9999}, {"schema": 2}):
            with self.subTest(fields):
                self.running.store.writer.execute("DELETE FROM token WHERE name = 'hil'")
                self.assertEqual(self.send(entries("leave", [leave(**fields)])), (200, []))
                self.assertNotIn("hil", self.names())

    def test_tailscale_is_not_asked_about_it_any_more(self):
        self.running.tailnet.peers = {"hil": (True, NOW), "red-mesa": (True, NOW)}
        self.send(entries("leave", [leave()]))
        self.running.view.look()
        self.assertEqual(self.running.store.read("SELECT DISTINCT machine FROM seen"), [("red-mesa",)])

    def test_it_joins_again_with_a_new_token(self):
        self.send(entries("leave", [leave("red-mesa")]), "red-mesa", TOKEN)
        self.refused("its old token opens nothing.*lhre leave", "add", "red-mesa", store.hash_of(TOKEN))
        self.assertIn("last-number 7\n", self.join(token=SECOND))
        self.assertEqual(self.send(entries("sample", [sample(NOW - 1, machine="red-mesa")]), "red-mesa", SECOND), (200, []))
        self.assertEqual(self.send([], "red-mesa", TOKEN)[0], 401)
        self.assertIn("red-mesa", self.names())
        machine = self.get("/api/v1/machines/red-mesa")[1]
        self.assertEqual(machine["mark"]["state"], "open")  # The mark from before it left does not hold any more.
        self.assertEqual([m["state"] for m in machine["marks"]], ["open", "closed"])
        self.assertEqual(self.running.store.read("SELECT name, ended_at FROM token ORDER BY added_at, ended_at IS NULL"),
                         [("red-mesa", NOW), ("red-mesa", None)])

    def test_end_does_the_same_for_a_machine_that_cannot_say_it(self):
        self.send(entries("job", [{**job(8), "id": "red-mesa-8", "machine": "red-mesa"}]), "red-mesa", TOKEN)
        self.assertEqual(self.get("/api/v1/jobs/red-mesa-8")[1]["state"], "running")
        self.assertIn("red-mesa is off the site", self.command("end", "red-mesa"))
        self.assertEqual(self.send([], "red-mesa", TOKEN)[0], 401)
        self.assertNotIn("red-mesa", self.names())
        # Nobody will ever say how it ended, and a job must not run for ever.
        found = self.get("/api/v1/jobs/red-mesa-8")[1]
        self.assertEqual((found["state"], found["reason"]), ("lost", "red-mesa left before the job ended"))
        self.assertIsNotNone(found["ended_at"])
        contract.check_job({key: value for key, value in found.items() if key != "load"})
        self.assertEqual(self.get("/api/v1/jobs/red-mesa-7")[1]["state"], "stopped")
        self.assertEqual(self.get("/api/v1/jobs?state=running")[1]["jobs"], [])
        self.command("end", "hil")
        self.assertEqual(self.send([], "hil")[0], 401)
        for name in ("red-mesa", "hil", "bevo-orion", "nothing"):
            self.refused("no token that counts", "end", name)


class Any(Case):
    def test_only_by_name_is_what_the_machine_says(self):
        for about, shown in ((ABOUT, None), ({**ABOUT, "only_by_name": True}, True), ({**ABOUT, "only_by_name": False}, False)):
            self.post({"machine": "hil", "about": about, "records": []})
            self.assertIs(self.get("/api/v1/machines/hil")[1]["only_by_name"], shown)


if __name__ == "__main__":
    unittest.main()
