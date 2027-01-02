"""How much of the time the machines are online and in use, from samples and looks at Tailscale that arrive over time."""

import datetime
import json
import random
import unittest

from lhre_machines.server import use
from lhre_machines.server.for_tests import ABOUT, NOW, Running, entries, example, sample

MINUTE, HOUR, DAY = 60, 3600, 86400
OWNERS = ("filed", "ci", "unfiled", "system")
# Dec 28, 2026, midnight in Austin, which is 6 hours behind UTC in winter.
MIDNIGHT = int(datetime.datetime(2026, 12, 28, 6, tzinfo=datetime.UTC).timestamp())
CONFIG = {"people": {}, "machine": [{"name": "red-mesa", "takes_jobs": True, "threads": 16}, {"name": "bevo-orion", "tailscale": "raspberrypi", "threads": 4}]}


class Time(unittest.TestCase):
    """Time goes on in steps of 2 minutes. Samples of the collectors and looks at Tailscale arrive in it."""

    def setUp(self):
        self.running = Running(self, config=CONFIG)
        self.clock, self.store, self.view = self.running.clock, self.running.store, self.running.view
        self.start_at(MIDNIGHT)

    def start_at(self, at):
        self.clock.now = self.view.started_at = at

    def go(self, hours, tailscale=None, server=True, **machines):
        """`tailscale` has who is online, and `machines` the load of those that send samples."""
        samples = {name: [] for name in machines}
        for _ in range(round(hours * 30)):
            self.clock.now += 120
            for name, load in machines.items():
                samples[name].append(("sample", sample(self.clock.now - 1, machine=name.replace("_", "-"), **{"interval": 120, **load})))
            if server:
                if machines:  # The next look asks who sent something lately.
                    for name, records in samples.items():
                        self.store.add(name.replace("_", "-"), {**ABOUT, "threads": 48 if name == "hil" else 12}, records, self.clock.now)
                        records.clear()
                self.running.tailnet.peers = {name: (online, self.clock.now) for name, online in (tailscale or {}).items()}
                self.running.tailnet.at = self.clock.now
                self.view.look()
        for name, records in samples.items():  # What waited while the server was down.
            self.store.add(name.replace("_", "-"), None, records, self.clock.now)

    def use(self, start=None, end=None):
        query = "&".join(f"{name}={at}" for name, at in (("from", start), ("to", end)) if at is not None)
        status, answer = self.running.get(f"/api/v1/use?{query}")
        self.assertEqual(status, 200, answer)
        return answer

    def of(self, name, *times):
        return next(m for m in self.use(*times)["machines"] if m["name"] == name)

    def near(self, shares, **wanted):
        for name, value in wanted.items():
            if value is None:
                self.assertIsNone(shares[name], name)
            else:
                self.assertAlmostEqual(shares[name], value, delta=0.006, msg=name)


class Shares(Time):
    def test_by_hand(self):
        """3 hours with 24 of 48 threads, 1 hour idle, and 2 hours off."""
        self.go(3, {"hil": True}, hil={"filed": 18, "unfiled": 5, "system": 1})
        self.go(1, {"hil": True}, hil={"system": 1})
        self.go(2, {"hil": False})
        hil = self.of("hil", MIDNIGHT, MIDNIGHT + 6 * HOUR)
        self.near(hil, online=4 / 6, in_use=3 / 4, load=(3 * 24 + 1) / 4 / 48)
        self.near(hil["by_owner"], filed=3 * 18 / 4 / 48, ci=0, unfiled=3 * 5 / 4 / 48, system=1 / 48)
        self.assertAlmostEqual(sum(hil["by_owner"].values()), hil["load"], places=6)

    def test_what_counts_as_use(self):
        for load, used in [({"system": 2.39}, 0), ({"system": 2.4}, 1), ({"system": 0.1, "jobs": {"hil-1": 0}}, 1), ({"system": 0.1, "idle_for": 1799}, 1),
                           ({"system": 0.1, "idle_for": 1800}, 0), ({"system": 0.1, "idle_for": None}, 0)]:
            with self.subTest(load):
                begin = self.clock.now
                self.go(1, {"hil": True}, hil=load)
                self.near(self.of("hil", begin, self.clock.now), online=1, in_use=used)

    def test_one_busy_minute_in_ten_is_a_tenth(self):
        """The mean of ten minutes would say that the machine was in use all the time."""
        for n in range(30):
            self.go(1 / 30, {"hil": True}, hil={"system": 48 if n % 5 == 0 else 0})
        self.near(self.of("hil", MIDNIGHT, self.clock.now), in_use=0.2, load=0.2)

    def test_a_silent_collector_is_not_an_idle_machine(self):
        self.go(2, {"hil": True}, hil={"filed": 24})
        self.go(6, {"hil": True})
        self.near(self.of("hil", MIDNIGHT, self.clock.now), online=1, in_use=1, load=24.5 / 48)
        hours = self.of("hil", MIDNIGHT, self.clock.now)["hours"]
        self.near(hours[1], online=1, in_use=1)
        self.near(hours[5], online=1, in_use=None, load=None, by_owner=None)

    def test_a_machine_that_is_off_has_0_and_not_null(self):
        self.go(1, {"hil": True, "red-mesa": True}, hil={})
        self.go(23, {"hil": False, "red-mesa": False})
        self.go(3, {"hil": False, "red-mesa": False})
        for name in ("hil", "red-mesa"):
            with self.subTest(name):
                one = self.of(name, MIDNIGHT, self.clock.now)
                self.near(one["days"][1], online=0, in_use=None, load=None)
                self.near(one["hours"][5], online=0, in_use=None)
                self.near(one, online=1 / 27)

    def test_time_that_nobody_watched_is_null_and_counts_nowhere(self):
        self.go(2, {"hil": True, "red-mesa": True}, hil={"filed": 24})
        self.clock.now += 3 * HOUR  # The server was down, and the collectors too.
        self.go(2, {"hil": True, "red-mesa": False}, hil={})
        for name, online in (("hil", 1), ("red-mesa", 0.5)):
            with self.subTest(name):
                one = self.of(name, MIDNIGHT, self.clock.now)
                self.near(one, online=online)
                self.assertEqual([hour is None for hour in one["hours"]], [False, False, True, True, True, False, False])
        self.near(self.of("hil", MIDNIGHT, self.clock.now), in_use=0.5)

    def test_samples_that_waited_count_for_the_time_when_the_server_was_down(self):
        self.go(5, server=False, hil={"filed": 24})
        self.go(1, {"hil": True}, hil={})
        hil = self.of("hil", MIDNIGHT, self.clock.now)
        self.near(hil, online=1, in_use=5 / 6)
        self.assertEqual(hil["tracked_since"], MIDNIGHT)

    def test_samples_count_also_when_tailscale_says_off(self):
        self.go(2, {"hil": False}, hil={"filed": 24})
        self.near(self.of("hil", MIDNIGHT, self.clock.now), online=1, in_use=1)

    def test_a_collector_with_a_name_that_tailscale_does_not_know(self):
        self.go(2, {"other": True}, hil={})
        self.go(2, {"other": True})
        # The collector counts as silent after 2 minutes, and a minute sample as 3.
        self.assertAlmostEqual(self.of("hil", MIDNIGHT, self.clock.now)["online"], 0.5, delta=0.02)

    def test_the_sleep_of_a_machine_is_not_covered_by_the_sample_after_it(self):
        self.go(1, {"hil": True}, hil={})
        self.go(4, {"hil": False})
        self.go(1 / 30, {"hil": True}, hil={"interval": 4 * HOUR, "filed": 24})
        hil = self.of("hil", MIDNIGHT, self.clock.now)
        self.assertAlmostEqual(hil["online"], 62 / 302, delta=0.01)
        # Nor does that one sample weigh as much as 4 hours.
        self.near(hil, in_use=2 / 62)

    def test_samples_and_tailscale_together_are_not_more_than_the_time(self):
        for _ in range(6):
            self.go(0.1, {"hil": True}, hil={})
            self.go(0.1, {"hil": False})
        # 6 of 12 minutes, and a state holds until the next look, which is 2 minutes later.
        self.assertAlmostEqual(self.of("hil", MIDNIGHT, self.clock.now)["online"], 6.5 / 12, delta=0.17)
        self.assertLess(self.of("hil", MIDNIGHT, self.clock.now)["online"], 0.75)
        begin = self.clock.now = self.clock.now + 2 * HOUR
        self.store.add("hil", None, [("sample", sample(begin + 60 * n, interval=120)) for n in range(60)], begin)
        self.clock.now += HOUR
        self.assertEqual(self.of("hil", begin, self.clock.now)["online"], 1)

    def test_against_a_count_of_each_minute(self):
        """Random hours of two machines. The expected shares come from a list with one entry for each look."""
        dice, truth = random.Random(11), {"hil": [], "red-mesa": []}
        for _ in range(60):
            part, seen, looked, filed = dice.choice([1 / 3, 1 / 2, 1, 2]), dice.random() < 0.7, dice.random() < 0.85, dice.choice([0, 0, 20])
            sends = seen and dice.random() < 0.8
            steps = round(part * 30)
            if looked:
                self.go(part, {"hil": seen, "red-mesa": seen}, **({"hil": {"filed": filed}} if sends else {}))
            else:
                self.go(part, server=False, **({"hil": {"filed": filed}} if sends else {}))
            truth["hil"] += [(seen if looked or sends else None, filed + 0.5 if sends else None)] * steps
            truth["red-mesa"] += [(seen if looked else None, None)] * steps
        for name, steps in truth.items():
            watched, measured = [s for s, _ in steps if s is not None], [b for _, b in steps if b is not None]
            one = self.of(name, MIDNIGHT, self.clock.now)
            with self.subTest(name):
                # Between two looks, a state holds. So each change can move one step of 2 minutes.
                self.assertAlmostEqual(one["online"], sum(watched) / len(watched), delta=0.02)
                if measured:
                    self.assertAlmostEqual(one["in_use"], sum(b > 2.4 for b in measured) / len(measured), delta=0.002)
                    self.assertAlmostEqual(one["load"], sum(measured) / len(measured) / 48, delta=0.002)


class Parts(Time):
    def test_days_and_hours_add_up_to_the_whole(self):
        self.go(20, {"hil": True}, hil={"filed": 24})
        self.go(20, {"hil": True}, hil={})
        one = self.of("hil", MIDNIGHT + 30 * MINUTE, self.clock.now)
        self.assertEqual([day["at"] for day in one["days"]], [MIDNIGHT, MIDNIGHT + DAY])
        self.near(one["days"][0], in_use=19.5 / 23.5)
        self.near(one["days"][1], in_use=0)
        self.assertEqual([hour["at"] for hour in one["hours"]], [MIDNIGHT + n * HOUR for n in range(40)])
        self.assertEqual([round(hour["in_use"], 1) for hour in one["hours"]], [1] * 20 + [0] * 20)
        self.near(one, in_use=19.5 / 39.5)

    def test_a_day_before_the_first_data_is_null(self):
        self.go(2, {"hil": True, "red-mesa": True}, hil={})
        answer = self.use()
        for one in answer["machines"]:
            with self.subTest(one["name"]):
                self.assertEqual(len(one["days"]), 8)
                known = one["name"] != "bevo-orion"
                self.assertEqual([day is not None for day in one["days"]], [False] * 7 + [known])
                self.assertEqual(one["tracked_since"] is not None and abs(one["tracked_since"] - MIDNIGHT) <= 600, known)
        self.assertEqual((answer["from"], answer["to"]), (self.clock.now - 7 * DAY, self.clock.now))
        self.assertEqual([day is not None for day in answer["team"]["days"]], [False] * 7 + [True])

    def test_hours_only_for_a_week_or_less(self):
        self.go(1, {"hil": True}, hil={})
        end = self.clock.now
        self.assertEqual(len(self.of("hil", end - 7 * DAY, end)["hours"]), 168)
        for one in (self.of("hil", end - 7 * DAY - 1, end), self.use(end - 7 * DAY - 1, end)["team"]):
            self.assertIsNone(one["hours"])
            self.assertEqual(len(one["days"]), 8)

    def test_the_days_of_a_year_are_days_in_austin(self):
        def utc(*when):
            return int(datetime.datetime(*when, tzinfo=datetime.UTC).timestamp())

        # The clocks change on Nov 1, 2026 and on Mar 14, 2027, at 2 AM.
        self.assertEqual(list(use.days(utc(2026, 10, 31, 12), utc(2026, 11, 2, 6, 1))), [
            (utc(2026, 10, 31, 5), utc(2026, 11, 1, 5)), (utc(2026, 11, 1, 5), utc(2026, 11, 2, 6)), (utc(2026, 11, 2, 6), utc(2026, 11, 3, 6))])
        self.assertEqual(list(use.days(utc(2027, 3, 14, 6), utc(2027, 3, 15, 5))), [(utc(2027, 3, 14, 6), utc(2027, 3, 15, 5))])
        year = list(use.days(utc(2026, 1, 1, 6), utc(2027, 1, 1, 6)))
        self.assertEqual((len(year), sorted({end - begin for begin, end in year})), (365, [23 * HOUR, 24 * HOUR, 25 * HOUR]))

    def test_the_day_with_25_hours(self):
        begin = int(datetime.datetime(2026, 11, 1, 5, tzinfo=datetime.UTC).timestamp())
        self.start_at(begin)
        self.go(20, {"hil": True}, hil={"filed": 24})
        self.go(6, {"hil": True}, hil={})
        one = self.of("hil", begin, self.clock.now)
        self.assertEqual([day["at"] for day in one["days"]], [begin, begin + 25 * HOUR])
        self.near(one["days"][0], in_use=20 / 25)
        self.assertEqual(len(one["hours"]), 26)

    def test_the_team_is_the_mean_by_threads(self):
        """hil has 48 threads, jet-sone 12 and red-mesa 16. The computer on a car takes no jobs."""
        self.go(4, {"hil": True, "red-mesa": False, "raspberrypi": True}, hil={"filed": 24}, jet_sone={})
        team = self.use(MIDNIGHT, self.clock.now)["team"]
        self.near(team, online=60 / 76, in_use=48 / 60, load=(48 * 24.5 / 48 + 12 * 0.5 / 12) / 60)
        self.near(team["by_owner"], filed=24 / 60, system=1 / 60)
        self.near(team["hours"][2], online=60 / 76, in_use=48 / 60)
        self.assertNotIn("up_since", team)

    def test_nobody_knows_anything(self):
        answer = self.use()
        empty = {"online": None, "in_use": None, "load": None, "by_owner": None, "tracked_since": None, "days": [None] * 7, "hours": [None] * 168}
        self.assertEqual(answer["team"], empty)
        self.assertEqual(answer["machines"][0], {"name": "red-mesa", **empty, "up_since": None})

    def test_wrong_questions(self):
        for query in (f"from={NOW}&to={NOW - 9}", f"from={MIDNIGHT + DAY}", "from=x", "from=1"):
            self.assertEqual(self.running.get(f"/api/v1/use?{query}")[0], 400, query)


class Kept(Time):
    """A year must be cheap, and a day that is over does not change."""

    def test_a_late_sample_changes_a_new_day_and_an_old_day_is_asked_once(self):
        self.go(24, {"hil": True}, hil={"filed": 24})
        self.near(self.of("hil", MIDNIGHT, MIDNIGHT + DAY), in_use=1)
        late = [("sample", sample(MIDNIGHT + 10 * n + 5, interval=10)) for n in range(4320)]
        self.store.add("hil", None, late, self.clock.now)
        self.near(self.of("hil", MIDNIGHT, MIDNIGHT + DAY), in_use=2 / 3)
        self.clock.now += 3 * DAY
        asked = []
        self.view.charts.reader.set_trace_callback(lambda sql: "covered" in sql and asked.append(sql))
        first = self.of("hil", MIDNIGHT, MIDNIGHT + DAY)
        questions = len(asked)
        self.assertGreater(questions, 0)
        self.assertEqual(self.of("hil", MIDNIGHT, MIDNIGHT + DAY), first)
        self.assertEqual(len(asked), questions)
        # A part of that day is another question.
        self.near(self.of("hil", MIDNIGHT, MIDNIGHT + 6 * HOUR), in_use=(6 * 1) / (6 * 2))
        self.near(self.of("hil", MIDNIGHT, MIDNIGHT + DAY), in_use=2 / 3)

    def test_looks_make_a_row_for_a_change_and_not_for_a_minute(self):
        self.go(10, {"red-mesa": True})
        self.go(5, {"red-mesa": False})
        self.clock.now += HOUR
        self.go(5, {"red-mesa": False})
        rows = self.store.read("SELECT from_at, to_at, online FROM seen WHERE machine = 'red-mesa'")
        self.assertEqual(rows, [(MIDNIGHT + 120, MIDNIGHT + 10 * HOUR + 120, 1), (MIDNIGHT + 10 * HOUR + 120, MIDNIGHT + 15 * HOUR, 0),
                                (MIDNIGHT + 16 * HOUR + 120, MIDNIGHT + 21 * HOUR, 0)])
        self.assertEqual(self.store.read("SELECT count(*) FROM seen WHERE machine = 'bevo-orion'"), [(0,)])

    def test_old_looks_go_after_a_year(self):
        self.store.look({"red-mesa": True}, NOW - 366 * DAY)
        self.store.look({"red-mesa": True}, NOW - 364 * DAY)
        self.store.drop_old(NOW)
        self.assertEqual(self.store.tracked_since("red-mesa"), NOW - 364 * DAY)

    def test_a_failed_look_says_nothing(self):
        self.running.tailnet.ask = lambda: "no json"
        self.assertFalse(self.running.tailnet.update())
        self.running.tailnet.ask = lambda: json.dumps({"Self": {"DNSName": "hil.x.", "Online": True}, "Peer": None})
        self.assertTrue(self.running.tailnet.update())

    def test_the_week_in_now_is_made_each_ten_minutes(self):
        self.go(4, {"hil": True, "red-mesa": True}, hil={"filed": 24})

        def week(name="hil"):
            return next(m for m in self.running.get("/api/v1/now")[1]["machines"] if m["name"] == name)["week"]

        first = week()
        self.near(first, online=1, in_use=1, load=24.5 / 48)
        self.assertEqual(set(first), {"online", "in_use", "load", "tracked_since"})
        self.near(week("red-mesa"), online=1, in_use=None, load=None)
        self.assertEqual(week("bevo-orion"), {"online": None, "in_use": None, "load": None, "tracked_since": None})
        self.store.add("hil", None, [("sample", sample(self.clock.now + n, interval=120)) for n in range(60)], self.clock.now)
        self.clock.now += 599
        self.assertEqual(week(), first)
        self.clock.now += 1
        self.near(week(), in_use=2 / 3)

    def test_a_slow_chart_does_not_hold_up_the_first_page(self):
        self.go(1 / 30, {"hil": True}, hil={})
        with self.view.charts.read_lock:
            self.assertEqual(self.running.get("/api/v1/now")[0], 200)
            self.assertEqual(self.running.post({"machine": "hil", "records": entries("sample", [sample(self.clock.now)])})[0], 200)


class Start(Time):
    def up_since(self, online=True):
        self.running.tailnet.peers, self.running.tailnet.at = {"hil": (online, self.clock.now)}, self.clock.now
        return self.of("hil")["up_since"]

    def send(self, at, boot_id, started=None):
        self.clock.now = at
        records = entries("sample", [sample(at, boot_id=boot_id)])
        if started:
            records += entries("event", [{"machine": "hil", "at": started, "kind": "boot", "text": "hil started"}])
        self.assertEqual(self.running.post({"machine": "hil", "about": ABOUT, "records": records})[1]["refused"], [])

    def test_a_machine_that_says_when_it_started(self):
        records = entries("sample", [sample(NOW)])
        for booted_at, shown in ((NOW - 400 * DAY, NOW - 400 * DAY), (None, None), (NOW + 900, None), ("x", None)):
            self.running.post({"machine": "hil", "about": {**ABOUT, "booted_at": booted_at}, "records": records})
            self.assertEqual(self.up_since(), shown)

    def test_up_since(self):
        self.send(NOW, "one")
        # The collector came long after the start, and nobody knows when that was.
        self.assertIsNone(self.up_since())
        self.send(NOW + 100, "one")
        self.assertIsNone(self.up_since())
        self.send(NOW + 1000, "two", started=NOW + 950)
        self.assertEqual(self.up_since(), NOW + 950)
        self.send(NOW + 2000, "two")
        self.store.add("hil", None, [("event", {"machine": "hil", "at": NOW + 1500, "kind": "disk", "text": "x"})], self.clock.now)
        self.assertEqual(self.up_since(), NOW + 950)
        # The next start has no event, because the collector came late. The old event must not count for it.
        self.send(NOW + 9000, "three")
        self.assertEqual(self.up_since(), NOW + 9000)
        self.send(NOW + 9100, "three")
        self.assertEqual(self.up_since(), NOW + 9000)
        self.clock.now += 600
        self.assertIsNone(self.up_since(online=False))

    def test_the_event_says_it_also_for_the_first_samples(self):
        self.send(NOW, "one", started=NOW - 90)
        self.assertEqual(self.up_since(), NOW - 90)


class Missing(unittest.TestCase):
    def test_why_a_number_is_missing(self):
        running = Running(self)
        good = {"cpu.pressure": "its kernel does not count it", "gpu.util": "no driver", "gpu.mem_used": "shared", "temps.cpu": "Windows does not give it"}
        for given, shown in ((good, good), ({**good, "other": "x", "gpu.temp": 5}, good), ({"gpu.util": " ", "gpu.temp": "x"}, {"gpu.temp": "x"}), (None, {}), ("x", {}), ({"gpu.temp": "t" * 999}, {"gpu.temp": "t" * 199 + "…"})):
            running.clock.now += 10
            record = {**example("sample.json"), "at": running.clock.now, "missing": given}
            self.assertEqual(running.post({"machine": "hil", "records": entries("sample", [record])})[1]["refused"], [])
            machine = running.get("/api/v1/machines/hil")[1]
            self.assertEqual(machine["sample"]["missing"], shown)
        running.clock.now += 10
        running.post({"machine": "hil", "records": entries("sample", [{**example("sample.json"), "at": running.clock.now}])})
        self.assertEqual(running.get("/api/v1/now")[1]["machines"][-1]["sample"]["missing"], {})


if __name__ == "__main__":
    unittest.main()
