"""The load over time: the coarse rows against a mean made here from the same samples."""

import contextlib
import io
import json
import pathlib
import random
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from lhre_machines.server import store, view
from lhre_machines.server.for_tests import HERE, NOW, Running, example, job, mark, sample

OWNERS = ("filed", "ci", "unfiled", "system")
DAY = 86400


def mean(values):
    values = list(values)
    return sum(values) / len(values)


class Load(unittest.TestCase):
    def setUp(self):
        self.running = Running(self)
        self.store = self.running.store

    def add(self, *samples, now=NOW):
        self.assertEqual(self.store.add("hil", None, [("sample", s) for s in samples], now), [])

    def load(self, start, end=NOW, points=300):
        status, answer = self.running.get(f"/api/v1/machines/hil/load?from={start}&to={end}&points={points}")
        self.assertEqual(status, 200, answer)
        return answer

    def three_hours(self):
        """Samples each 10 s with other numbers each time, and 20 minutes without any."""
        dice, samples = random.Random(7), []
        for at in range(NOW - 3 * 3600, NOW, 10):
            if not NOW - 7200 <= at < NOW - 6000:
                filed = dice.uniform(0, 30)
                samples.append(sample(at, filed, dice.uniform(0, 2), dice.uniform(0, 9), dice.uniform(0.1, 1),
                                      jobs={"hil-430": filed * 0.75} if at > NOW - 5400 else {},
                                      temps={"cpu": dice.uniform(40, 80), "gpu": 30}))
        return samples

    def test_each_resolution_shows_the_mean_of_the_samples(self):
        samples = self.three_hours()
        self.add(*samples)
        for points, step in [(1000, 20), (300, 60), (100, 120), (36, 600), (4, 3600)]:
            load = self.load(NOW - 3 * 3600, points=points)
            with self.subTest(step):
                self.assertEqual(load["step"], step)
                self.assertLessEqual(len(load["t"]), points)
                for i, at in enumerate(load["t"]):
                    here = [s for s in samples if at <= s["at"] < at + step]
                    if not here:
                        self.assertIsNone(load["busy"][i])
                        self.assertIsNone(load["by_job"]["hil-430"][i])
                        continue
                    for owner in OWNERS:
                        self.assertAlmostEqual(load["by_owner"][owner][i], mean(s["cpu"]["by_owner"][owner] for s in here), delta=0.006)
                    self.assertAlmostEqual(load["busy"][i], sum(load["by_owner"][o][i] for o in OWNERS), places=6)
                    self.assertAlmostEqual(load["busy_max"][i], max(s["cpu"]["busy"] for s in here), delta=0.006)
                    self.assertAlmostEqual(load["by_job"]["hil-430"][i], mean(s["cpu"]["by_job"].get("hil-430", 0) for s in here), delta=0.006)
                    self.assertAlmostEqual(load["by_job_max"]["hil-430"][i], max(s["cpu"]["by_job"].get("hil-430", 0) for s in here), delta=0.006)
                    self.assertAlmostEqual(load["temp"][i], mean(s["temps"]["cpu"] for s in here), delta=0.51)

    def test_a_pause_of_the_collector_is_a_gap(self):
        self.add(*self.three_hours())
        load = self.load(NOW - 3 * 3600, points=300)
        gap = [at for at, busy in zip(load["t"], load["busy"], strict=True) if busy is None]
        self.assertEqual((gap[0], gap[-1] + load["step"]), (NOW - 7200, NOW - 6000))
        self.assertTrue(all(load[part][load["t"].index(gap[0])] is None for part in ("memory", "gpu", "temp", "memory_max")))

    def test_samples_that_come_a_little_late_make_no_gap(self):
        for interval, machine in ((10, "hil"), (60, "jet-sone")):
            at, samples = NOW - 7000.0, []
            while at < NOW:
                samples.append(sample(int(at), machine=machine, interval=interval))
                at += interval * 1.04
            self.assertEqual(self.store.add(machine, None, [("sample", s) for s in samples], NOW), [])
            load = self.running.get(f"/api/v1/machines/{machine}/load?from={NOW - 6900}&to={NOW - 60}&points=2000")[1]
            self.assertNotIn(None, load["busy"])

    def test_samples_in_any_order_and_batch_give_the_same_rows(self):
        samples = self.three_hours()
        self.add(*samples)
        whole = self.load(NOW - 3 * 3600)
        other = Running(self)
        random.Random(3).shuffle(samples)
        for start in range(0, len(samples), 50):
            other.store.add("hil", None, [("sample", s) for s in samples[start:start + 50]], NOW)
        again = other.get(f"/api/v1/machines/hil/load?from={NOW - 3 * 3600}&to={NOW}&points=300")[1]
        self.assertEqual(whole["t"], again["t"])
        for one, two in zip(whole["busy"], again["busy"], strict=True):
            self.assertEqual(one is None, two is None)
            self.assertAlmostEqual(one or 0, two or 0, delta=0.02)

    def test_a_sample_that_comes_during_the_answer_does_no_harm(self):
        self.add(sample(NOW - 3000, filed=5, jobs={"hil-430": 5}))

        def write(sql):
            if "FROM job_load" in sql:
                self.running.view.charts.reader.set_trace_callback(None)
                self.add(sample(NOW - 300, filed=5, jobs={"hil-430": 5}))

        self.running.view.charts.reader.set_trace_callback(write)
        self.assertEqual([v for v in self.load(NOW - 3600)["busy"] if v], [5.5])
        self.assertEqual([v for v in self.load(NOW - 3600)["busy"] if v], [5.5, 5.5])

    def test_a_machine_without_gpu_or_sensor_shows_null(self):
        self.add(sample(NOW - 30, gpu=[], temps={}), sample(NOW - 20, gpu=[], temps={"cpu": None}))
        load = self.load(NOW - 60)
        self.assertEqual({*load["gpu"], *load["temp"]}, {None})
        gpu = sample(NOW)["gpu"][0]
        self.add(*(sample(NOW - 600 + 10 * i, gpu=[{**gpu, "util": 60}] if i < 2 else []) for i in range(6)))
        load = self.load(NOW - 600, NOW - 540, points=2)
        self.assertEqual(load["gpu"][0], 60)

    def test_old_rows_go_and_coarse_rows_stay(self):
        for days in (1.9, 2.1, 29.9, 30.1, 364.9, 365.1):
            self.add(sample(NOW - int(days * DAY), filed=days), now=NOW)
        self.store.drop_old(NOW)
        rows = self.store.read("SELECT step, filed FROM load ORDER BY step, at DESC")
        self.assertEqual(rows, [(10, 1.9), (60, 1.9), (60, 2.1), (60, 29.9),
                                (600, 1.9), (600, 2.1), (600, 29.9), (600, 30.1), (600, 364.9)])

    def test_each_range_finds_rows_that_still_exist(self):
        samples = [sample(NOW - int(days * DAY), filed=5) for days in (0.01, 1.9, 2.5, 29, 40, 300)]
        self.add(*samples)
        self.store.drop_old(NOW)
        for days in (0.02, 1.95, 2.6, 29.5, 41, 301, 365):
            for points in (10, 300, 2000):
                with self.subTest(days=days, points=points):
                    load = self.load(NOW - int(days * DAY), points=points)
                    self.assertLessEqual(len(load["t"]), points)
                    found = {at for at, busy in zip(load["t"], load["busy"], strict=True) if busy}
                    self.assertEqual(found, {s["at"] // load["step"] * load["step"] for s in samples if s["at"] >= load["from"]})

    def test_a_short_range_long_ago_finds_the_coarse_rows(self):
        for days in (1, 10, 100):
            at = NOW - days * DAY
            self.add(sample(at, filed=days))
            self.store.drop_old(NOW)
            with self.subTest(days):
                self.assertIn(days + 0.5, self.load(at - 1800, at + 1800, points=300)["busy"])

    def test_a_batch_that_comes_again_after_days_keeps_the_better_row(self):
        samples = [sample(NOW - 3 * DAY + 10 * i, filed=i) for i in range(6)]
        self.add(*samples)
        self.store.drop_old(NOW)
        before = self.store.read("SELECT * FROM load")
        self.add(samples[5])
        self.store.drop_old(NOW)
        self.assertEqual(self.store.read("SELECT * FROM load"), before)

    def test_work_is_kept_for_a_week_at_one_a_minute(self):
        work = example("work.json")
        for at in (NOW - 8 * DAY, NOW - 6 * DAY, NOW - 6 * DAY + 30, NOW - 60):
            self.store.add("hil", None, [("work", {**work, "at": at})], NOW)
        self.store.drop_old(NOW)
        self.assertEqual(len(self.store.read("SELECT at FROM work")), 2)
        self.assertEqual(self.store.work("hil", NOW - 6 * DAY + 45)["at"], NOW - 6 * DAY + 30)
        self.assertIsNone(self.store.work("hil", NOW - 5 * DAY))

    def test_over_the_limit_the_oldest_load_goes_and_no_job(self):
        self.store.add("hil", None, [("job", job(n, filed_at=NOW - 300 * DAY)) for n in range(1, 40)], NOW)
        for days in range(300, 0, -3):
            self.add(*(sample(NOW - days * DAY + 600 * i, jobs={f"hil-{n}": 0.5 for n in range(30)}) for i in range(20)))
        self.store.drop_old(NOW)
        self.assertEqual(self.store.read("SELECT min(at) FROM load")[0][0] // DAY, (NOW - 300 * DAY) // DAY)
        size = self.store.size()
        logs = self.store.read("SELECT count(rest) FROM job")
        self.store.drop_old(NOW, limit=size // 2)
        self.assertEqual(self.store.read("SELECT count(rest) FROM job"), logs)
        self.assertLessEqual(self.store.size(), size // 2)
        oldest, newest = self.store.read("SELECT min(at), max(at) FROM load WHERE step = 600")[0]
        self.assertGreater(oldest, NOW - 250 * DAY)
        self.assertGreater(newest, NOW - 4 * DAY)
        self.assertEqual(self.store.read("SELECT count(*) FROM job"), [(39,)])

    def test_data_stays_after_a_restart(self):
        self.add(sample(NOW - 5, filed=3))
        self.store.add("hil", None, [("job", job()), ("mark", mark())], NOW)
        again = store.Store(self.running.path)
        self.addCleanup(again.close)
        self.assertEqual(again.machines(), self.store.machines())
        self.assertEqual(again.job("hil-430"), job())
        self.assertEqual(again.marks("hil", 5), [mark()])


class OldTables(unittest.TestCase):
    """version_2.sql is a real database of version 2, as text. The server changes it at its start and keeps each row."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        self.path = self.folder / "live" / "machines.sqlite"
        self.path.parent.mkdir()
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.executescript((HERE / "version_2.sql").read_text(encoding="utf-8"))
            db.execute("PRAGMA journal_mode = WAL")
        self.before = self.rows(self.path)
        self.assertEqual(self.before["version"], [(2,)])

    def rows(self, path):
        """All rows of all tables, with the columns of version 2."""
        with contextlib.closing(sqlite3.connect(path)) as db:
            tables = [name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT IN ('seen', 'token') ORDER BY name")]
            found = {"version": db.execute("PRAGMA user_version").fetchall()}
            for table in tables:
                columns = [c for _, c, *_ in db.execute(f"PRAGMA table_info({table})") if (table, c) not in (("load", "covered"), ("load", "used"), ("machine", "boot"))]
                found[table] = sorted(db.execute(f"SELECT {', '.join(columns)} FROM {table}").fetchall(), key=str)
            return found

    def open(self, path=None):
        with contextlib.redirect_stderr(io.StringIO()):
            opened = store.Store(path or self.path)
        self.addCleanup(opened.close)
        return opened

    def same(self, after):
        self.assertEqual(set(after), set(self.before))
        for table, rows in self.before.items():
            if table == "version":
                continue
            self.assertEqual(len(after[table]), len(rows), table)
            self.assertGreater(len(rows), 0, table)
            for old, new in zip(rows, after[table], strict=True):
                for one, two in zip(old, new, strict=True):
                    if isinstance(one, float):
                        self.assertAlmostEqual(one, two, places=6)
                    elif table == "machine" and isinstance(one, str) and '"cpu":{' in one:
                        self.assertEqual({"missing": {}, **json.loads(one)}, json.loads(two))
                    else:
                        self.assertEqual(one, two, table)

    def test_all_rows_stay(self):
        opened = self.open()
        after = self.rows(self.path)
        self.assertEqual(after["version"], [(4,)])
        self.same(after)
        self.assertEqual(opened.job("hil-423")["log_tail"], example("job_failed.json")["log_tail"])
        self.assertEqual(opened.name_of("ada@example.org"), "Ada P.")

    def test_the_tables_are_those_of_a_new_file(self):
        def tables(opened):
            names = opened.read("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name")
            return names, [opened.read(f"SELECT name, type, pk FROM pragma_table_info('{name}')") for _, name in names]

        self.assertEqual(tables(self.open()), tables(self.open(self.folder / "new.sqlite")))

    def test_old_rows_get_their_use_from_their_load(self):
        """In the ten minutes of hil, 5 of the first 30 samples have 47.5 threads and the others 0.5. Then 15 have 2.4 and 15 have 2.41."""
        opened = self.open()
        for step in (10, 60, 600):
            with self.subTest(step):
                self.assertEqual(opened.read("SELECT sum(covered), sum(used) FROM load WHERE machine = 'hil' AND step = ? AND at > ?", step, NOW - DAY), [(600, 350)])
                # 0.5 of 12 threads is less than 5%. The samples of this one come each 60 s.
                self.assertEqual(opened.read("SELECT sum(covered), sum(used) FROM load WHERE machine = 'jet-sone' AND step = ?", step), [(600, 0)])
        # Only the coarse rows are left from 40 and 41 days ago.
        self.assertEqual(opened.read("SELECT n, covered, used FROM load WHERE at < ? ORDER BY at", NOW - DAY), [(1, 10, 0), (3, 30, 30)])
        self.assertEqual((opened.up_since("hil"), opened.tracked_since("hil")), (NOW - 9000, (NOW - 41 * DAY) // 600 * 600))

    def test_a_stop_in_the_middle_changes_nothing(self):
        real, calls = store._roll_up, []
        crash = self.folder / "crash"

        def stop(*args):
            calls.append(1)
            if len(calls) == 9:
                # What is on the disk when the power goes off now.
                shutil.copytree(self.path.parent, crash, ignore=shutil.ignore_patterns("backup", "*-shm"))
                raise KeyboardInterrupt
            return real(*args)

        with mock.patch.object(store, "_roll_up", stop), self.assertRaises(KeyboardInterrupt):
            self.open()
        for path in (self.path, crash / self.path.name):
            with self.subTest(path.parent.name):
                left = self.rows(path)
                self.assertEqual(left, self.before)
                self.open(path)
                self.same(self.rows(path))

    def test_the_old_file_stays_beside_it(self):
        self.open()
        copy = self.path.parent / "backup" / "before-version-3.sqlite"
        self.assertEqual(self.rows(copy), self.before)

    def test_it_goes_on_with_the_new_tables(self):
        opened = self.open()
        opened.add("hil", None, [("sample", sample(NOW + 10 * n, jobs={"hil-430": 0})) for n in range(6)], NOW + 60)
        opened.look({"hil": True}, NOW)
        self.assertEqual(opened.read("SELECT sum(covered), sum(used) FROM load WHERE machine = 'hil' AND step = 60 AND at >= ?", NOW), [(60, 60)])
        opened.close()
        again = self.open()
        self.assertEqual(again.read("SELECT count(*) FROM seen"), [(1,)])

    def test_a_version_that_nobody_knows_is_refused(self):
        for version in (1, 5):
            with contextlib.closing(sqlite3.connect(self.path)) as db:
                db.execute(f"PRAGMA user_version = {version}")
            with self.subTest(version), self.assertRaisesRegex(SystemExit, f"has version {version}"):
                self.open()


class Version3(unittest.TestCase):
    """version_3.sql is a real database of version 3, as the live one is."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name) / "live" / "machines.sqlite"
        self.path.parent.mkdir()
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.executescript((HERE / "version_3.sql").read_text(encoding="utf-8"))
            db.execute("PRAGMA journal_mode = WAL")
        self.before = self.rows(self.path)
        self.assertEqual(self.before["version"], [(3,)])
        self.assertTrue(all(self.before.values()))

    def rows(self, path):
        with contextlib.closing(sqlite3.connect(path)) as db:
            tables = [name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            return {"version": db.execute("PRAGMA user_version").fetchall(), **{table: db.execute(f"SELECT * FROM {table}").fetchall() for table in tables}}

    def open(self, path=None):
        with contextlib.redirect_stderr(io.StringIO()) as said:
            store.Store(path or self.path).close()
        return said.getvalue()

    def test_each_row_stays_as_it_was(self):
        self.assertIn("to version 4", self.open())
        self.assertEqual(self.rows(self.path), {**self.before, "version": [(4,)], "token": []})
        self.assertEqual(self.rows(self.path.parent / "backup" / "before-version-4.sqlite"), self.before)
        self.assertEqual(self.open(), "")  # It changes once.

    def test_a_stop_in_the_middle_changes_nothing(self):
        crash, add = self.path.parent.with_name("crash"), store.CHANGES[3]

        def stop(*args):
            add(*args)
            # What is on the disk when the power goes off now.
            shutil.copytree(self.path.parent, crash, ignore=shutil.ignore_patterns("backup", "*-shm"))
            raise KeyboardInterrupt

        with mock.patch.dict(store.CHANGES, {3: stop}), self.assertRaises(KeyboardInterrupt):
            self.open()
        for path in (self.path, crash / self.path.name):
            with self.subTest(path.parent.name):
                self.assertEqual(self.rows(path), self.before)
                self.open(path)
                self.assertEqual(self.rows(path), {**self.before, "version": [(4,)], "token": []})


class Backup(unittest.TestCase):
    MORNING = 1798452000  # Dec 28, 2026, 10:00 UTC.

    def setUp(self):
        self.running = Running(self)
        self.store, self.folder = self.running.store, self.running.path.parent / "backup"

    def names(self):
        return sorted(path.name for path in self.folder.iterdir())

    def test_one_backup_a_night_and_the_last_seven_stay(self):
        self.store.back_up(self.MORNING - 1)
        self.assertEqual(self.names(), ["machines-2026-12-27.sqlite"])
        self.store.back_up(self.MORNING)
        self.assertEqual(self.names(), ["machines-2026-12-27.sqlite", "machines-2026-12-28.sqlite"])
        (self.folder / "before-the-move.sqlite").write_text("of a person", encoding="utf-8")
        for hour in range(-1, 9 * 24):
            self.store.back_up(self.MORNING + hour * 3600)
        self.assertEqual(self.names(), ["before-the-move.sqlite", *(f"machines-{day}.sqlite" for day in (
            "2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02", "2027-01-03", "2027-01-04", "2027-01-05"))])

    def test_a_backup_is_the_whole_database_of_that_moment(self):
        self.store.add("hil", None, [("job", example("job_failed.json")), ("sample", sample(NOW - 60, filed=3)), ("mark", mark())], NOW)
        self.store.back_up(NOW)
        self.store.add("hil", None, [("job", job(5))], NOW)
        self.store.back_up(NOW + 3600)  # Once a night is enough.
        copy = store.Store(self.folder / "machines-2026-12-28.sqlite")
        self.addCleanup(copy.close)
        self.assertEqual(copy.job("hil-423"), example("job_failed.json"))
        self.assertEqual((copy.machines(), copy.marks("hil", 5)), (self.store.machines(), [mark()]))
        self.assertIsNone(copy.job("hil-5"))

    def test_a_copy_that_was_cut_off_is_no_backup(self):
        self.folder.mkdir()
        (self.folder / "new.sqlite").write_bytes(b"half of a copy")
        self.store.back_up(NOW)
        self.assertEqual(self.names(), ["machines-2026-12-28.sqlite"])

    def test_a_damaged_copy_does_not_push_out_a_good_one(self):
        self.store.add("hil", None, [("job", job(n)) for n in range(200)], NOW)
        for day in range(8):
            self.store.back_up(NOW + day * DAY)
        good = self.names()
        self.store.writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with self.running.path.open("r+b") as file:
            file.seek(20 * 4096)
            file.write(b"x" * 4096 * 20)
        with self.assertRaisesRegex(sqlite3.DatabaseError, "damaged|malformed"):
            self.store.back_up(NOW + 9 * DAY)
        self.assertEqual([name for name in self.names() if name != "new.sqlite"], good)


class Jobs(unittest.TestCase):
    def setUp(self):
        self.running = Running(self)
        for n in range(1, 8):
            self.running.send("job", job(
                n, filed_at=NOW - 1000 * n, title=["Gate laps", "100% of tire_sweep"][n % 2],
                person=["Ada Park", "Ben Ortiz"][n > 4], command=f"run{n}.sh",
                **({} if n < 3 else {"state": "finished", "ended_at": NOW - 1000 * n + 500, "exit_code": 0})))

    def numbers(self, query=""):
        status, answer = self.running.get("/api/v1/jobs" + query)
        self.assertEqual(status, 200, answer)
        return [int(j["id"].removeprefix("hil-")) for j in answer["jobs"]]

    def test_filters(self):
        for query, found in [
            ("", [1, 2, 3, 4, 5, 6, 7]), ("?state=running", [1, 2]), ("?state=finished,running&limit=3", [1, 2, 3]),
            ("?person=Ben%20Ortiz", [5, 6, 7]), ("?machine=hil&state=finished", [3, 4, 5, 6, 7]), ("?machine=jet-sone", []),
            ("?q=laps", [2, 4, 6]), ("?q=LAPS+ben", [6]), ("?q=run4.sh", [4]), ("?q=100%25", [1, 3, 5, 7]),
            ("?q=e_s", [1, 3, 5, 7]), ("?q=e%5Cs", []), ("?q=0%25o", []), ("?q=hil-3", [3]), ("?q='", []),
            # Job 4 ran from NOW - 4000 to NOW - 3500.
            (f"?from={NOW - 3500}&to={NOW - 2999}", [3, 4]), (f"?from={NOW - 3499}&to={NOW - 3000}", []),
            (f"?from={NOW - 900}", [1, 2]),
        ]:
            with self.subTest(query):
                self.assertEqual(self.numbers(query), found)

    def test_pages_have_each_job_once_also_at_the_same_second(self):
        for n in (21, 22, 23):
            self.running.send("job", job(n, filed_at=NOW - 2000))
        seen, pages, query = [], 0, "?limit=2"
        while query and pages < 20:
            pages += 1
            answer = self.running.get("/api/v1/jobs" + query)[1]
            self.assertLessEqual(len(answer["jobs"]), 2)
            seen += [j["id"] for j in answer["jobs"]]
            query = f"?limit=2&before={answer['before']}" if answer["before"] else None
        self.assertEqual(seen, [f"hil-{n}" for n in (1, 23, 22, 21, 2, 3, 4, 5, 6, 7)])
        self.assertEqual(pages, 5)

    def test_lists_leave_out_logs_and_runs_and_one_job_has_them(self):
        full = example("job_failed.json")
        self.running.send("job", full)
        listed = self.running.get("/api/v1/jobs?state=failed")[1]["jobs"][0]
        self.assertEqual(listed, {**full, "log_tail": "", "units": {**full["units"], "items": []}})
        alone = self.running.get(f"/api/v1/jobs/{full['id']}")[1]
        self.assertEqual((alone["log_tail"], alone["units"]), (full["log_tail"], full["units"]))

    def test_one_job_has_the_load_while_it_ran(self):
        start = NOW - 3600
        samples = [sample(start + 10 * i, filed=12, unfiled=3, jobs={"hil-50": 8, "hil-51": 4}) for i in range(-60, 360)]
        self.running.store.add("hil", None, [("sample", s) for s in samples], NOW)
        self.running.send("job", job(50, started_at=start, ended_at=start + 1800, state="finished", filed_at=start))
        load = self.running.get("/api/v1/jobs/hil-50")[1]["load"]
        self.assertEqual((load["from"], load["to"]), (start, start + 1800))
        self.assertEqual(set(load["by_job"]["hil-50"]), {8})
        self.assertEqual(set(load["by_owner"]["unfiled"]), {3})
        # The load of a machine names the 20 jobs with the most load, and here also the one that was asked for.
        many = {f"hil-{n}": n / 100 for n in range(60, 90)}
        self.running.store.add("hil", None, [("sample", sample(NOW - 55, filed=30, jobs=many))], NOW)
        self.running.send("job", job(60, started_at=NOW - 70, ended_at=NOW - 50, state="finished", filed_at=start))
        load = self.running.get("/api/v1/jobs/hil-60")[1]["load"]
        # Jobs 50 and 51 have more load than all of these.
        self.assertEqual(set(load["by_job"]), {"hil-50", "hil-51", "hil-60", *(f"hil-{n}" for n in range(73, 90))})
        self.running.send("job", job(52, started_at=None, state="queued"))
        self.assertIsNone(self.running.get("/api/v1/jobs/hil-52")[1]["load"])

    def test_wrong_questions_get_an_error(self):
        for query in ("jobs?state=done", "jobs?limit=0", "jobs?limit=501", "jobs?limit=x", "jobs?before=x", "jobs?from=x",
                      "jobs?from=nan", "machines/hil/load?points=0", "machines/hil/load?points=2001",
                      f"machines/hil/load?from={NOW}", f"machines/hil/load?from={NOW - 5}&to={NOW - 9}"):
            with self.subTest(query):
                self.assertEqual(self.running.get("/api/v1/" + query)[0], 400)
        for path in ("jobs/hil-999", "machines/nobody", "machines/nobody/load", "nothing", "jobs/hil-1/log"):
            with self.subTest(path):
                self.assertEqual(self.running.get("/api/v1/" + path)[0], 404)


class Steps(unittest.TestCase):
    def test_there_are_never_more_points_than_asked(self):
        dice = random.Random(1)
        for _ in range(3000):
            end = NOW - dice.randrange(0, 300 * DAY)
            start, points = end - dice.randrange(1, 800 * DAY), dice.choice([1, 2, 7, 300, 2000])
            source, step = view.pick_step(start, end, points, dice.choice([10, 60]), NOW)
            self.assertEqual(step % source, 0)
            self.assertLessEqual(-(-end // step) - start // step, points)


if __name__ == "__main__":
    unittest.main()
