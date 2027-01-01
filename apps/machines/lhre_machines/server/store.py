"""The SQLite file of the server: the load, the work, the jobs, the marks and the events.

The load is kept in three steps of time. Each new sample also brings its minute and its ten
minutes up to date. So a late sample needs no special care, and a coarse row is never behind.
"""

import contextlib
import hashlib
import itertools
import json
import pathlib
import re
import sqlite3
import sys
import threading
import time
import zlib

from ..contract import COMMAND, EVENTS, LOST, Invalid, check_name
from . import marks
from .fields import EVENTS_KEPT, MOST_JOBS, SAMPLES_KEPT, WORK_KEPT

MINUTE, DAY = 60, 86400
# Step of the load rows, and for how long they stay.
KEPT = {10: SAMPLES_KEPT, 60: 30 * DAY, 600: 365 * DAY}
JOBS_KEPT = 2 * 365 * DAY
LIMIT = 2 * 10**9
# What one machine can hold, in rows and in bytes. So a machine that sends too much loses its own
# records, and not those of the others. One year of hil with 10 jobs a day has 125 MB of logs.
JOBS, MARKS, EVENTS_HELD = 20_000, 5_000, 10_000
# For each step of the load. A year of hil has 53,000 rows in a step, and two jobs in each row.
ROWS, JOB_ROWS = 60_000, 300_000
WORK_BYTES, JOB_BYTES, LOG_BYTES = 100 * 10**6, 100 * 10**6, 250 * 10**6
# After this many new bytes, do not wait for the next hour.
GROWN = 100 * 10**6
# How much of the jobs of one machine fits into the answer about all machines, and into one page of a list.
RECENT, RECENT_BYTES, PAGE_BYTES = 200, 400_000, 4 * 10**6
# One chart reads at most this many parts of jobs. A year of hil has about 5,000.
LOAD_PARTS = 100_000
# What one answer about a part of the time axis can have, for each machine and for all of them.
TIME_MARKS, TIME_JOBS = 200, 500
# A machine is in use when a filed job runs, when this part of its threads is busy, or (Beam) when somebody
# moved the mouse or a key not longer ago than this.
IDLE_BELOW, HANDS = 0.05, 30 * MINUTE
# A sample covers the time since the one before, but not the sleep of a machine.
COVERS = 2 * MINUTE
# Tailscale is asked each minute. After a longer pause, nobody knows what was in between.
LOOK_GAP = 150
BACKUPS = 7
# 10:00 UTC is 4 or 5 in the morning in Austin.
NIGHT = 10 * 3600
VERSION = 4

# What Tailscale said about a machine. One row for each time without a change, and not one for each look.
SEEN = "CREATE TABLE seen (machine TEXT, from_at REAL, to_at REAL, online INT, PRIMARY KEY (machine, from_at)) WITHOUT ROWID"
# Who may send. The table has only the SHA-256 of a token, so a copy of this file opens nothing.
TOKEN = "CREATE TABLE token (sha256 TEXT PRIMARY KEY, name TEXT, added_at REAL, ended_at REAL) WITHOUT ROWID"
TABLES = SEEN + ";" + TOKEN + """;
CREATE TABLE machine (name TEXT PRIMARY KEY, about TEXT, sample TEXT, work TEXT, folders TEXT, boot TEXT);
CREATE TABLE load (
  machine TEXT, step INT, at INT, n INT, filed REAL, ci REAL, unfiled REAL, system REAL,
  busy_max REAL, memory REAL, memory_max REAL, gpu REAL, temp REAL, covered REAL, used REAL,
  PRIMARY KEY (machine, step, at)) WITHOUT ROWID;
CREATE TABLE job_load (
  machine TEXT, step INT, at INT, job TEXT, total REAL, cpu_max REAL,
  PRIMARY KEY (machine, step, at, job)) WITHOUT ROWID;
CREATE TABLE work (machine TEXT, at INT, body BLOB, PRIMARY KEY (machine, at)) WITHOUT ROWID;
CREATE TABLE job (
  id TEXT PRIMARY KEY, machine TEXT, rev INT, state TEXT, person TEXT, filed_at REAL, ended_at REAL,
  text TEXT, body TEXT, failed TEXT, rest BLOB);
CREATE INDEX job_times ON job (filed_at, ended_at);
CREATE INDEX job_ended ON job (ended_at);
CREATE TABLE mark (
  number INTEGER PRIMARY KEY, machine TEXT, from_at REAL, body TEXT, UNIQUE (machine, from_at, body));
CREATE TABLE event (
  machine TEXT, at REAL, kind TEXT, text TEXT, PRIMARY KEY (machine, at, kind, text)) WITHOUT ROWID;
CREATE TABLE attention (key TEXT PRIMARY KEY, at REAL) WITHOUT ROWID;
CREATE TABLE person (number INTEGER PRIMARY KEY, id TEXT, name TEXT, email TEXT);
"""

# The mean of the samples in a group of rows. `n` is the number of samples in one row. A row of
# `job_load` has the sum over its samples, because a job is not there in each of them.
MEANS = ", ".join(f"sum(n * {c}) / sum(n)" for c in ("filed", "ci", "unfiled", "system"))
# A sample without a GPU or a sensor does not count in its mean.
LOOSE = ", ".join(f"sum(n * {c}) / sum(CASE WHEN {c} IS NULL THEN 0 ELSE n END)" for c in ("gpu", "temp"))
ROW = f"sum(n), {MEANS}, max(busy_max), sum(n * memory) / sum(n), max(memory_max), {LOOSE}, sum(covered), sum(used)"


def dump(value):
    # No browser can read NaN or Infinity, so they must never get out.
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def short(job):
    """A job for a list: without the log and the runs, and with the start of a long command."""
    command = job["command"]
    return {**job, "log_tail": "", "units": job["units"] and {**job["units"], "items": []},
            "command": command if command is None or len(command) <= COMMAND else command[:COMMAND - 1] + "…"}


def _pack(value):
    return zlib.compress(dump(value).encode(), 6)


def _unpack(data):
    return json.loads(zlib.decompress(data))


def busy_from(threads):
    """The load at which a machine is busy. 2.4 of 48 threads is just enough, also after the rounding of a computer."""
    return IDLE_BELOW * threads - 1e-6


def _in_use(sample):
    """If the machine was in use, as CONTRACT.md says. The coarser rows could not tell it any more."""
    cpu, idle_for = sample["cpu"], sample["idle_for"]
    return bool(cpu["by_job"]) or cpu["busy"] >= busy_from(cpu["threads"]) or (idle_for is not None and idle_for < HANDS)


class Reader:
    """Reads the database over a connection of its own. One slow question holds up only the others of its reader."""

    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.reader = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.reader.execute("PRAGMA query_only = ON")
        self.read_lock = threading.Lock()

    def close(self):
        self.reader.close()

    def read(self, sql, *values):
        with self.read_lock:
            return self.reader.execute(sql, values).fetchall()

    def machines(self):
        """{name: {"about", "sample", "work", "folders"}} of all machines that sent something."""
        return {name: dict(zip(("about", "sample", "work", "folders"),
                               (json.loads(v) if v else None for v in values), strict=True))
                for name, *values in self.read("SELECT name, about, sample, work, folders FROM machine")}

    def work(self, machine, at):
        """What ran at a time in the last days, or None."""
        rows = self.read("SELECT body FROM work WHERE machine = ? AND at <= ? AND at > ? ORDER BY at DESC LIMIT 1",
                         machine, at, at - 5 * MINUTE)
        return _unpack(rows[0][0]) if rows else None

    def marks(self, machine, limit):
        """The marks of a machine, newest first."""
        with self.read_lock:
            return _marks(self.reader, machine, limit)

    def people(self):
        """The id and the name of each member. Never the email."""
        return [{"id": number, "name": name} for number, name in self.read("SELECT id, name FROM person ORDER BY number")]

    def name_of(self, email):
        """The name of the member with this email, in small letters, or None."""
        rows = self.read("SELECT name FROM person WHERE email = ? ORDER BY number LIMIT 1", email)
        return rows[0][0] if rows else None

    def events(self, machine, limit, kinds=EVENTS):
        """The events of a machine, newest first."""
        return [dict(zip(("machine", "at", "kind", "text"), row, strict=True)) for row in self.read(
            f"SELECT machine, at, kind, text FROM event WHERE machine = ? AND kind IN ({', '.join('?' * len(kinds))}) "
            "ORDER BY at DESC, kind DESC LIMIT ?", machine, *kinds, limit)]

    def attention(self):
        return dict(self.read("SELECT key, at FROM attention"))

    def recent_jobs(self, since):
        """Active jobs, and jobs that ended after `since`, each with its first failed units.

        Two values: the list, and {machine: the number of jobs that did not fit}. What runs comes
        first, then the line in its order, then jobs with a failure, then the newest.
        """
        found, left, held = [], {}, {}
        for machine, number, body, failed in self.read(
                "WITH recent AS (SELECT rowid AS row, machine AS owner, count(*) OVER (PARTITION BY machine) AS number, "
                "row_number() OVER (PARTITION BY machine ORDER BY ended_at IS NOT NULL, "  # A null comes first, so what runs does.
                "CASE state WHEN 'queued' THEN filed_at END, failed = '[]' AND state IN ('finished', 'stopped'), ended_at DESC) AS place "
                "FROM job WHERE ended_at IS NULL OR ended_at > ?) "
                "SELECT owner, number, body, failed FROM recent JOIN job ON job.rowid = row WHERE place <= ? ORDER BY owner, place",
                since, RECENT):
            left.setdefault(machine, number)
            held[machine] = held.get(machine, 0) + len(body.encode())
            if held[machine] <= RECENT_BYTES:
                left[machine] -= 1
                found.append((json.loads(body), json.loads(failed)))
        return found, left

    def owners(self, machine, source, step, start, end):
        """{time: mean threads of each owner} for each step between two times."""
        return {at: row for at, *row in self.read(
            f"SELECT at / ?1 * ?1 AS bucket, {MEANS} FROM load WHERE machine = ?2 AND step = ?3 AND at >= ?4 AND at < ?5 GROUP BY bucket",
            step, machine, source, start, end)}

    def marks_between(self, machine, start, end):
        """(mark, the time of the next one or None) of the last marks that held in this time, oldest first."""
        return [(json.loads(body), next_at) for body, next_at in self.read(
            "SELECT body, next_at FROM (SELECT number AS row, from_at AS begin, lead(from_at) OVER (ORDER BY from_at, number) AS next_at "
            "FROM mark WHERE machine = ?) JOIN mark ON number = row WHERE begin < ? AND (next_at IS NULL OR next_at > ?) "
            "ORDER BY begin DESC, row DESC LIMIT ?", machine, end, start, TIME_MARKS)][::-1]

    def jobs_between(self, start, end, now):
        """(jobs as JSON texts, how many more) of all machines that waited or ran in this time, the longest in it first."""
        rows = self.read(
                "WITH longest AS (SELECT rowid AS row, count(*) OVER () AS number, min(ifnull(ended_at, ?3), ?2) - max(filed_at, ?1) AS seen "
                "FROM job WHERE filed_at < ?2 AND (ended_at IS NULL OR ended_at >= ?1) ORDER BY seen DESC, row LIMIT ?4) "
                "SELECT number, body FROM longest JOIN job ON job.rowid = row ORDER BY seen DESC, row", start, end, now, TIME_JOBS)
        sizes = itertools.accumulate(len(body) for _, body in rows)
        found = [body for (_, body), size in zip(rows, sizes, strict=True) if size <= PAGE_BYTES]
        return found, rows[0][0] - len(found) if rows else 0

    def measured(self, machine, start, end, size):
        """{time: (seconds covered by samples, seconds in use, thread-seconds of each owner)} for pieces of `size` seconds."""
        return {at: sums for at, *sums in self.read(
            "SELECT at / ?1 * ?1 AS piece, sum(covered), sum(used), sum(covered * filed), sum(covered * ci), sum(covered * unfiled), sum(covered * system) "
            "FROM load WHERE machine = ?2 AND step = 600 AND at >= ?3 AND at < ?4 GROUP BY piece", size, machine, start, end)}

    def covered(self, machine, start, end):
        """{time: seconds covered by samples} for each ten minutes."""
        return dict(self.read("SELECT at, covered FROM load WHERE machine = ? AND step = 600 AND at >= ? AND at < ?", machine, start, end))

    def seen(self, machine, start, end):
        """(from, to, online) of what Tailscale said in this time."""
        return self.read("SELECT from_at, to_at, online FROM seen WHERE machine = ? AND to_at > ? AND from_at < ? ORDER BY from_at", machine, start, end)

    def tracked_since(self, machine):
        """The time of the first thing that we know about a machine, or None."""
        known = [at for sql in ("SELECT min(at) FROM load WHERE machine = ? AND step = 600", "SELECT min(from_at) FROM seen WHERE machine = ?")
                 for at, in self.read(sql, machine) if at is not None]
        return min(known, default=None)

    def up_since(self, machine):
        """When the machine started, or None.

        The collector says it in an event when it starts soon after the machine. Else the first sample
        with another `boot_id` is the best that we have, if we saw the change.
        """
        rows = self.read("SELECT boot, about FROM machine WHERE name = ?", machine)
        about = json.loads(rows[0][1]) if rows and rows[0][1] else {}
        if about.get("booted_at"):
            return about["booted_at"]
        boot = json.loads(rows[0][0]) if rows and rows[0][0] else {"first_at": None, "before": None}
        started = self.read("SELECT max(at) FROM event WHERE machine = ? AND kind = 'boot'", machine)[0][0]
        return started if started is not None and started > (boot["before"] or 0) else boot["first_at"]

    def ended_at(self, number):
        """When a job ended. None if it goes on, or if nobody here knows it."""
        rows = self.read("SELECT ended_at FROM job WHERE id = ?", number)
        return rows[0][0] if rows else None

    def job(self, number):
        rows = self.read("SELECT body, rest FROM job WHERE id = ?", number)
        if not rows:
            return None
        job = json.loads(rows[0][0])
        if rows[0][1] is None:
            job["log_tail"] = f"The server dropped this old log. It can still be on {job['machine']}, in {job['out']}.\n"
            return job
        rest = _unpack(rows[0][1])
        job.update(log_tail=rest["log_tail"], command=rest["command"])
        if job["units"]:
            job["units"]["items"] = rest["items"]
        return job

    def jobs(self, states=(), person=None, machine=None, words=(), start=None, end=None, before=None, limit=50):
        """(jobs without logs and units, newest first; if there are more). `before` is (filed_at, id) of the last one seen."""
        where, values = ["1"], []
        if states:
            where.append(f"state IN ({', '.join('?' * len(states))})")
            values += states
        for column, value in (("person", person), ("machine", machine)):
            if value is not None:
                where.append(f"{column} = ?")
                values.append(value)
        for word in words:
            where.append(r"text LIKE ? ESCAPE '\'")
            values.append("%" + word.replace("\\", r"\\").replace("%", r"\%").replace("_", r"\_") + "%")
        # A job belongs to a time range when it waited or ran in a part of it.
        if start is not None:
            where.append("(ended_at IS NULL OR ended_at >= ?)")
            values.append(start)
        if end is not None:
            where.append("filed_at < ?")
            values.append(end)
        if before is not None:
            where.append("(filed_at, id) < (?, ?)")
            values += before
        found, size = [], 0
        with self.read_lock, contextlib.closing(self.reader.execute(
                f"SELECT body FROM job WHERE {' AND '.join(where)} ORDER BY filed_at DESC, id DESC", values)) as rows:
            for body, in rows:
                size += len(body)
                if len(found) == limit or size > PAGE_BYTES:
                    return found, True
                found.append(json.loads(body))
        return found, False

    def minutes(self, machine, since, job=None):
        """[(time, threads by owner, threads of the job)] for each minute since a time."""
        return [(at, dict(zip(("filed", "ci", "unfiled", "system"), owners, strict=True)), own or 0)
                for at, *owners, own in self.read(
                    "SELECT at, filed, ci, unfiled, system, (SELECT total / l.n FROM job_load j WHERE j.machine = l.machine "
                    "AND j.step = 60 AND j.at = l.at AND j.job = ?1) FROM load l "
                    "WHERE machine = ?2 AND step = 60 AND at >= ?3 ORDER BY at", job, machine, since)]

    def load(self, machine, source, step, start, end):
        """The load between two times, for each step, from the rows that are `source` seconds long.

        Two values: {time: (samples, filed, ci, unfiled, system, busy_max, memory, memory_max, gpu, temp, covered, used)},
        and [(job, time, sum over the samples, maximum)].
        """
        where = "WHERE machine = ?2 AND step = ?3 AND at >= ?4 AND at < ?5"
        values = (step, machine, source, start, end)
        with self.read_lock:
            # One look at the data, so that a sample that comes now is in both answers or in none.
            self.reader.execute("BEGIN")
            try:
                rows = self.reader.execute(f"SELECT at / ?1 * ?1 AS bucket, {ROW} FROM load {where} GROUP BY bucket", values).fetchall()
                jobs = self.reader.execute("SELECT job, at / ?1 * ?1 AS bucket, sum(total), max(cpu_max) "
                                           f"FROM job_load {where} GROUP BY job, bucket LIMIT {LOAD_PARTS}", values).fetchall()
            finally:
                self.reader.execute("COMMIT")
        return {at: row for at, *row in rows}, jobs


def hash_of(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Store(Reader):
    def __init__(self, path, tokens=None):
        """`tokens` is [tokens] of the config, as {name: token}."""
        self.of_config = {hash_of(token): name for name, token in (tokens or {}).items()}
        self.writer = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.write_lock = threading.Lock()
        self.grown = 0
        try:
            self._prepare(path)
        except BaseException:
            self.writer.close()
            raise
        super().__init__(path)

    def _prepare(self, path):
        self.writer.execute("PRAGMA journal_mode = WAL")
        self.writer.execute("PRAGMA synchronous = NORMAL")
        version = self.writer.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            self.writer.executescript(f"BEGIN; {TABLES} PRAGMA user_version = {VERSION}; COMMIT;")
        elif version in CHANGES:
            for old in range(version, VERSION):
                self._change(path, old + 1, CHANGES[old])
        elif version != VERSION:
            raise SystemExit(f"{path} has version {version} of the tables. This server needs version {VERSION}.")

    def close(self):
        super().close()
        self.writer.close()

    def _change(self, path, version, work):
        """Change a database to the next version, in one transaction. A stop in the middle changes nothing."""
        copy = pathlib.Path(path).parent / "backup" / f"before-version-{version}.sqlite"
        print(f"changing {path} to version {version}. A copy of it as it was stays in {copy}", file=sys.stderr, flush=True)
        copy.parent.mkdir(exist_ok=True)
        with contextlib.closing(sqlite3.connect(copy)) as target:
            self.writer.backup(target)
        with self._writing() as db:
            work(self, db)
            db.execute(f"PRAGMA user_version = {version}")

    def _add_use(self, db):
        """To version 3."""
        for sql in ("ALTER TABLE load ADD COLUMN covered REAL", "ALTER TABLE load ADD COLUMN used REAL", "ALTER TABLE machine ADD COLUMN boot TEXT", SEEN,
                    "DROP INDEX job_filed", "CREATE INDEX job_times ON job (filed_at, ended_at)"):
            db.execute(sql)
        for machine, sample in db.execute("SELECT name, sample FROM machine WHERE sample IS NOT NULL").fetchall():
            sample = json.loads(sample)
            # Version 2 did not say how long a sample covers, nor if a job ran. Most machines send at the same pace.
            db.execute("UPDATE load SET covered = n * ?2, used = CASE WHEN filed + ci + unfiled + system >= ?3 THEN n * ?2 ELSE 0 END "
                       "WHERE machine = ?1", (machine, min(sample["interval"], MINUTE), busy_from(sample["cpu"]["threads"])))
            self._keep(db, machine, sample=dump({"missing": {}, **sample}), boot=dump({"id": sample["boot_id"], "first_at": None, "before": None}))
            # Where the samples are still there, they say more than the mean of a minute.
            for fine, step in ((10, 60), (60, 600)):
                for at, in db.execute("SELECT DISTINCT at / ?1 * ?1 FROM load WHERE machine = ?2 AND step = ?3", (step, machine, fine)).fetchall():
                    _roll_up(db, machine, fine, step, at)

    def _add_tokens(self, db):
        """To version 4."""
        db.execute(TOKEN)

    @contextlib.contextmanager
    def _writing(self):
        with self.write_lock:
            self.writer.execute("BEGIN IMMEDIATE")
            try:
                yield self.writer
            except BaseException:
                self.writer.execute("ROLLBACK")
                raise
            self.writer.execute("COMMIT")

    def read(self, sql, *values):
        with self.read_lock:
            return self.reader.execute(sql, values).fetchall()

    # ---- who may send ----

    def sender(self, token):
        """The machine with this token, or None. A token that ended opens nothing, also if the config still has it."""
        sha256 = hash_of(token)
        rows = self.read("SELECT name, ended_at FROM token WHERE sha256 = ?", sha256)
        if rows:
            return rows[0][0] if rows[0][1] is None else None
        return self.of_config.get(sha256)

    def members(self):
        """{name: if it has a token that counts} of each machine that ever had one. A machine without one has left."""
        rows = self.read("SELECT sha256, name, ended_at IS NULL FROM token")
        ours = [*((name, bool(counts)) for _, name, counts in rows),
                *((name, True) for sha256, name in self.of_config.items() if sha256 not in {row[0] for row in rows})]
        return {name: (name, True) in ours for name, _ in ours}

    def join(self, name, sha256, now):
        """Take the token of a new machine, and return the highest number that a job of this machine ever had.

        A token that is here already changes nothing. So the same call can come again.
        """
        check_name(name)
        if not re.fullmatch("[0-9a-f]{64}", sha256) or sha256 == hash_of(""):
            raise Invalid("this is not the SHA-256 of a token")
        with self._writing() as db:
            row = db.execute("SELECT name, ended_at FROM token WHERE sha256 = ?", (sha256,)).fetchone()
            owner, ended_at = row or (self.of_config.get(sha256), None)
            if owner not in (None, name):
                raise Invalid(f"this token belongs to {owner}. Each machine needs its own")
            if ended_at is not None:
                raise Invalid(f"{name} left, and its old token opens nothing any more. Type `lhre leave --why TEXT` on {name}. "
                              "That removes the token. Then join again")
            if not owner:
                if self.members().get(name):
                    raise Invalid(f"{name} has another token, so this is another computer, or it lost its token. If the old one is gone: end {name}")
                db.execute("INSERT INTO token VALUES (?, ?, ?, NULL)", (sha256, name, now))
            # A new machine with an old name counts on, because the server takes each number only once.
            return db.execute("SELECT ifnull(max(CAST(substr(id, ?) AS INT)), 0) FROM job WHERE machine = ?", (len(name) + 2, name)).fetchone()[0]

    def end(self, name, now):
        """Do what the record `leave` does, for a machine that cannot send it."""
        if not self.members().get(name):
            raise Invalid(f"{name} has no token that counts")
        with self._writing() as db:
            self._end(db, name, now)

    def _end(self, db, name, now):
        db.execute("UPDATE token SET ended_at = ? WHERE name = ? AND ended_at IS NULL", (now, name))
        db.executemany("INSERT OR IGNORE INTO token VALUES (?, ?, ?, ?)",
                       [(sha256, name, now, now) for sha256, owner in self.of_config.items() if owner == name])
        # Nobody will say any more how these ended.
        for number, body in db.execute("SELECT id, body FROM job WHERE machine = ? AND ended_at IS NULL", (name,)).fetchall():
            body = dump({**json.loads(body), "state": LOST, "ended_at": now, "reason": f"{name} left before the job ended"})
            db.execute("UPDATE job SET state = ?, ended_at = ?, body = ? WHERE id = ?", (LOST, now, body, number))
        # The last mark says "closed", and it would hold for a machine that joins again with this name.
        newest = _marks(db, name, 1)
        if newest and newest[0]["state"] != "open":
            self._mark(db, marks.new(newest, name, now, state="open", via="lhre"), now)

    # ---- write ----

    def add(self, machine, about, records, now):
        """Store one batch in one transaction. Return the texts of the records that it refused."""
        refused, minutes = [], set()
        with self._writing() as db:
            if about:
                self._keep(db, machine, about=dump(about))
            for kind, record in records:
                try:
                    if kind == "sample":
                        minutes |= self._sample(db, record)
                    else:
                        getattr(self, f"_{kind}")(db, record, now)
                except Invalid as error:
                    refused.append(str(error))
            for at in sorted(minutes):
                _roll_up(db, machine, 10, 60, at)
            for at in sorted({at // 600 * 600 for at in minutes}):
                _roll_up(db, machine, 60, 600, at)
        if self.grown > GROWN:
            self.drop_old(now)
        return refused

    @staticmethod
    def _keep(db, machine, **columns):
        for column, value in columns.items():
            db.execute(f"INSERT INTO machine (name, {column}) VALUES (?, ?) "
                       f"ON CONFLICT (name) DO UPDATE SET {column} = excluded.{column}", (machine, value))

    def _last(self, db, machine, column):
        row = db.execute(f"SELECT {column} FROM machine WHERE name = ?", (machine,)).fetchone()
        return json.loads(row[0]) if row and row[0] else None

    def _sample(self, db, sample):
        machine, at, cpu, memory = sample["machine"], int(sample["at"]), sample["cpu"], sample["memory"]
        gpu = max((g["util"] for g in sample["gpu"] if g["util"] is not None), default=None)
        temp = max((t for t in sample["temps"].values() if t is not None), default=None)
        owners, covered = cpu["by_owner"], min(sample["interval"], COVERS)
        # The sample that came first stays, so the same batch can come two times.
        new = db.execute(
            "INSERT OR IGNORE INTO load VALUES (?, 10, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (machine, at, owners["filed"], owners["ci"], owners["unfiled"], owners["system"],
             sum(owners.values()), memory["used"], memory["used"], gpu, temp, covered, covered if _in_use(sample) else 0)).rowcount
        if not new:
            return set()
        db.executemany("INSERT INTO job_load VALUES (?, 10, ?, ?, ?, ?)",
                       [(machine, at, job, threads, threads) for job, threads in cpu["by_job"].items()])
        self.grown += 100 * (1 + len(cpu["by_job"]))
        last = self._last(db, machine, "sample")
        if last is None or last["at"] < sample["at"]:
            self._keep(db, machine, sample=dump(sample))
            boot = self._last(db, machine, "boot")
            if boot is None or boot["id"] != sample["boot_id"]:
                # The first sample of all says nothing about when the machine started.
                self._keep(db, machine, boot=dump({"id": sample["boot_id"], "first_at": boot and sample["at"], "before": last and last["at"]}))
        return {at // MINUTE * MINUTE}

    def _work(self, db, work, now):
        machine = work["machine"]
        folders = work.pop("folders", None)
        if folders is not None:
            self._keep(db, machine, folders=dump(folders))
        body = _pack(work)
        self.grown += len(body)
        db.execute("INSERT OR REPLACE INTO work VALUES (?, ?, ?)", (machine, int(work["at"]) // MINUTE * MINUTE, body))
        last = self._last(db, machine, "work")
        if last is None or last["at"] < work["at"]:
            self._keep(db, machine, work=dump(work))

    def _job(self, db, job, now):
        known = db.execute("SELECT rev, filed_at FROM job WHERE id = ?", (job["id"],)).fetchone()
        if known and known[1] != job["filed_at"]:
            # A machine that lost its records counts from 1 again. Keep the old job.
            raise Invalid(f"job {job['id']}: another job already has this number")
        if job["rev"] is None:  # It was wrong. Take the record, or its end could be lost.
            job["rev"] = known[0] + 1 if known else 0
        if known and known[0] >= job["rev"]:
            return
        items = job["units"]["items"] if job["units"] else []
        body = dump(short(job))
        rest = _pack({"log_tail": job["log_tail"], "items": items, "command": job["command"]})
        self.grown += len(body) + len(rest)
        failed = [f"{i['name']}, exit {i['exit_code']}" for i in items if i["exit_code"]]
        words = [job[k] for k in ("id", "title", "person", "agent", "command", "folder", "result", "reason")]
        db.execute("INSERT OR REPLACE INTO job VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            job["id"], job["machine"], job["rev"], job["state"], job["person"], job["filed_at"], job["ended_at"],
            " ".join(w[:2000] for w in [*words, *job["refs"]] if w), body, dump(failed[:3]), rest))

    def _mark(self, db, mark, now):
        db.execute("INSERT OR IGNORE INTO mark (machine, from_at, body) VALUES (?, ?, ?)",
                   (mark["machine"], mark["from_at"], dump(mark)))

    def change_mark(self, machine, change):
        """Store a new mark. `change` makes (mark, answer) from the newest mark, and no other comes between."""
        with self._writing() as db:
            mark, answer = change(_marks(db, machine, 1))
            self._mark(db, mark, None)
        return answer

    def _people(self, db, record, now):
        """All members of the Slack workspace. Their emails stay in this file."""
        db.execute("DELETE FROM person")
        db.executemany("INSERT INTO person (id, name, email) VALUES (?, ?, ?)",
                       [(p["id"], p["name"], p["email"] and p["email"].lower()) for p in record["people"]])

    def _event(self, db, event, now):
        db.execute("INSERT OR IGNORE INTO event VALUES (?, ?, ?, ?)",
                   (event["machine"], event["at"], event["kind"], event["text"]))

    def _leave(self, db, leave, now):
        self._end(db, leave["machine"], now)
        print(f"{leave['machine']} left. {leave['person']}: {leave['why']}", file=sys.stderr, flush=True)

    def look(self, states, now):
        """What Tailscale says now, as {machine: online}. A state holds until the next look."""
        with self._writing() as db:
            for machine, online in states.items():
                last = db.execute("SELECT from_at, to_at, online FROM seen WHERE machine = ? ORDER BY from_at DESC LIMIT 1", (machine,)).fetchone()
                if last and last[1] < now <= last[1] + LOOK_GAP:
                    db.execute("UPDATE seen SET to_at = ? WHERE machine = ? AND from_at = ?", (now, machine, last[0]))
                    if last[2] == online:
                        continue
                db.execute("INSERT OR REPLACE INTO seen VALUES (?, ?, ?, ?)", (machine, now, now, online))

    def keep_attention(self, items):
        with self._writing() as db:
            db.execute("DELETE FROM attention")
            db.executemany("INSERT INTO attention VALUES (?, ?)", items.items())

    def drop_old(self, now, limit=LIMIT):
        """Drop what is past its time, or more than one machine can hold.

        Over the limit, drop the oldest load and work of the machine that holds the most, and then its logs.
        """
        self.grown = 0
        machines = [name for name, in self.read(
            "SELECT name FROM machine UNION SELECT machine FROM job UNION SELECT machine FROM mark UNION SELECT machine FROM event")]
        for step, kept in KEPT.items():
            self._drop_load(machines, [step], now - kept)
        self._drop_work(machines, now - WORK_KEPT)
        with self._writing() as db:
            db.execute("DELETE FROM event WHERE at < ?", (now - EVENTS_KEPT,))
            db.execute("DELETE FROM seen WHERE to_at < ?", (now - KEPT[600],))
            db.execute("DELETE FROM job WHERE ended_at < ?", (now - JOBS_KEPT,))
        for machine in machines:
            self._drop_more(machine)
        while self.size() > limit:
            # The next one only when the largest has nothing more to give.
            if not any(self._give(machine, now) for machine in sorted(machines, key=self.held_by, reverse=True)):
                print(f"the database has {self.size()} bytes, and nothing old is left to drop", file=sys.stderr, flush=True)
                return

    def held_by(self, machine):
        """About how many bytes a machine holds."""
        return sum(number or 0 for sql in (
            "SELECT 120 * count(*) FROM load WHERE machine = ?", "SELECT 60 * count(*) FROM job_load WHERE machine = ?",
            "SELECT sum(length(body)) FROM work WHERE machine = ?",
            "SELECT sum(length(body) + length(text) + ifnull(length(rest), 0)) FROM job WHERE machine = ?",
        ) for number, in self.read(sql, machine))

    def _give(self, machine, now):
        """Drop the oldest tenth of the load and the work of a machine, else half of its logs. False if there is nothing."""
        oldest = min(at for sql in ("SELECT min(at) FROM load WHERE machine = ?", "SELECT min(at) FROM work WHERE machine = ?")
                     for at in (self.read(sql, machine)[0][0] or now,))
        if oldest < now - DAY:
            before = min(oldest + max(DAY, (now - oldest) // 10), now - DAY)
            self._drop_load([machine], KEPT, before)
            self._drop_work([machine], before)
            return True
        logs = self.read("SELECT count(rest) FROM job WHERE machine = ?", machine)[0][0]
        if logs:
            with self._writing() as db:
                db.execute("UPDATE job SET rest = NULL WHERE id IN (SELECT id FROM job WHERE machine = ? AND rest IS NOT NULL "
                           "ORDER BY ended_at IS NULL, filed_at LIMIT ?)", (machine, (logs + 1) // 2))
        return bool(logs)

    def _drop_more(self, machine):
        """Drop the oldest records of a machine that holds too many. The logs of old jobs go before the jobs."""
        # A job that has not ended goes last.
        line = "OVER (ORDER BY ended_at IS NOT NULL, filed_at DESC, id)"
        for sql, *values in (
            ("DELETE FROM mark WHERE number IN (SELECT number FROM mark WHERE machine = ?1 "
             "ORDER BY from_at DESC, number DESC LIMIT -1 OFFSET ?2)", MARKS),
            ("DELETE FROM event WHERE machine = ?1 AND at <= "
             "(SELECT at FROM event WHERE machine = ?1 ORDER BY at DESC LIMIT 1 OFFSET ?2)", EVENTS_HELD),
            *((f"DELETE FROM {table} WHERE machine = ?1 AND step = {step} AND at <= "
               f"(SELECT at FROM {table} WHERE machine = ?1 AND step = {step} ORDER BY at DESC LIMIT 1 OFFSET ?2)", rows)
              for table, rows in (("load", ROWS), ("job_load", JOB_ROWS)) for step in KEPT),
            ("DELETE FROM work WHERE machine = ?1 AND at IN (SELECT at FROM (SELECT at, sum(length(body)) "
             "OVER (ORDER BY at DESC) AS held FROM work WHERE machine = ?1) WHERE held > ?2)", WORK_BYTES),
            (f"UPDATE job SET rest = NULL WHERE id IN (SELECT id FROM (SELECT id, rest IS NULL AS gone, sum(length(rest)) {line} "
             "AS held FROM job WHERE machine = ?1) WHERE held > ?2 AND NOT gone)", LOG_BYTES),
            (f"DELETE FROM job WHERE id IN (SELECT id FROM (SELECT id, row_number() {line} AS place, "
             f"sum(length(body) + length(text)) {line} AS held FROM job WHERE machine = ?1) WHERE place > ?2 OR held > ?3)", JOBS, JOB_BYTES),
        ):
            with self._writing() as db:
                db.execute(sql, (machine, *values))

    def _drop_load(self, machines, steps, before):
        for machine in machines:
            for step in steps:
                for table in ("load", "job_load"):
                    with self._writing() as db:
                        db.execute(f"DELETE FROM {table} WHERE machine = ? AND step = ? AND at < ?",
                                   (machine, step, before))

    def _drop_work(self, machines, before):
        for machine in machines:
            with self._writing() as db:
                db.execute("DELETE FROM work WHERE machine = ? AND at < ?", (machine, before))

    def back_up(self, now):
        """Copy the whole database into the folder `backup` beside it, once a night. Keep the last 7.

        The copy is one look at the data, and nobody waits for it.
        """
        folder = self.path.parent / "backup"
        target = folder / f"machines-{time.strftime('%Y-%m-%d', time.gmtime(now - NIGHT))}.sqlite"
        if target.exists():
            return
        folder.mkdir(exist_ok=True)
        new = folder / "new.sqlite"
        new.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(self.path)) as source, contextlib.closing(sqlite3.connect(new)) as copy:
            source.backup(copy)
            found = copy.execute("PRAGMA quick_check(1)").fetchone()[0]
        if found != "ok":
            raise sqlite3.DatabaseError(f"the copy is damaged, so the older ones stay: {found}")
        new.replace(target)
        for old in sorted(folder.glob("machines-????-??-??.sqlite"))[:-BACKUPS]:
            old.unlink()

    def size(self):
        """The bytes in use. SQLite fills dropped pages again, so the file does not shrink."""
        (pages,), (free,), (page,) = (
            self.read(f"PRAGMA {name}")[0] for name in ("page_count", "freelist_count", "page_size"))
        return (pages - free) * page


# What changes a database of this version to the next one.
CHANGES = {2: Store._add_use, 3: Store._add_tokens}


def _marks(db, machine, limit):
    return [json.loads(body) for body, in db.execute(
        "SELECT body FROM mark WHERE machine = ? ORDER BY from_at DESC, number DESC LIMIT ?", (machine, limit)).fetchall()]


def _roll_up(db, machine, source, step, at):
    """Make the row of `step` seconds at `at` from the finer rows."""
    here = (machine, source, at, at + step)
    n, *row = db.execute(
        f"SELECT {ROW} FROM load WHERE machine = ? AND step = ? AND at >= ? AND at < ?", here).fetchone()
    old = db.execute("SELECT n FROM load WHERE machine = ? AND step = ? AND at = ?", (machine, step, at)).fetchone()
    if old and old[0] > n:
        # An old batch came again after its samples were dropped. The row from all samples stays.
        return
    db.execute("INSERT OR REPLACE INTO load VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (machine, step, at, n, *row))
    db.execute("DELETE FROM job_load WHERE machine = ? AND step = ? AND at = ?", (machine, step, at))
    db.execute(
        "INSERT INTO job_load SELECT machine, ?2, ?3, job, sum(total), max(cpu_max) FROM job_load "
        "WHERE machine = ?1 AND step = ?4 AND at >= ?3 AND at < ?3 + ?2 GROUP BY job ORDER BY sum(total) DESC LIMIT ?5",
        (machine, step, at, source, MOST_JOBS))
