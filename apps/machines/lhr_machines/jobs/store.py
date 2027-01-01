"""Where the job records are: all in SQLite, and the active ones also in memory (/run).

A full disk or a broken database must not stop a job. So /run has what agentd needs to go on after
a crash, and SQLite has the history.
"""

import json
import logging
import os
import pathlib
import sqlite3

from lhr_machines.contract import ENDED

TABLE = """CREATE TABLE IF NOT EXISTS jobs (
    number INTEGER PRIMARY KEY, state TEXT, kind TEXT, ended_at REAL, record TEXT, own TEXT)"""
INDEX = "CREATE INDEX IF NOT EXISTS jobs_of_a_kind ON jobs (kind, number)"


def load(path):
    """The JSON of a file of ours. None if there is no such file, or if a power cut left a broken one."""
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError as error:
        logging.warning("%s is broken, so agentd goes on without it: %s", path, error)
        return None


def write(path, text, mode=0o644, beside=None):
    """Replace a file in one step. A reader sees the old text or the new one, never a half.

    If another user can write in the folder of `path`, `beside` is a folder of root on the same disk.
    The new file starts there, because a name in the folder of another user can be a link. The
    rename at the end replaces a link and does not follow it.
    """
    path = pathlib.Path(path)
    new = pathlib.Path(beside or path.parent) / f"{path.name}.new"
    new.write_text(text, encoding="utf-8")
    new.chmod(mode)
    os.replace(new, path)


class Store:
    """`problem` says why records are not on the disk, or is None. `news` has texts for the team."""

    def __init__(self, path, live, clock):
        self._path, self._live, self._clock = pathlib.Path(path), pathlib.Path(live), clock
        self._live.mkdir(parents=True, exist_ok=True)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._db = None
        self._number = self._path.with_name("last-number")  # also when the database is broken
        self._unsaved = {}
        self.problem, self.news = None, []

    def _open(self):
        self._db = sqlite3.connect(self._path, isolation_level=None)
        try:
            # In this mode a write does not wait for the disk, which takes seconds on a busy machine.
            self._db.execute("PRAGMA journal_mode = WAL")
            self._db.execute("PRAGMA synchronous = NORMAL")
            self._db.execute(TABLE)
            self._db.execute(INDEX)
        except sqlite3.Error:
            self.close()
            raise

    def _run(self, query, *values):
        try:
            if self._db is None:
                self._open()
            return self._db.execute(query, values).fetchall()
        except sqlite3.DatabaseError as error:
            # The subclasses say "full" or "locked". This class itself says that the file is broken.
            if type(error) is sqlite3.DatabaseError:
                self._put_aside(error)
            raise

    def _put_aside(self, error):
        """Keep a broken file for a person. The next call makes a new one."""
        self.close()
        broken = f"{self._path}.broken-{int(self._clock())}"
        for end in ("", "-wal", "-shm"):
            if os.path.exists(f"{self._path}{end}"):
                os.replace(f"{self._path}{end}", f"{broken}{end}")
        self.news.append(f"The job database was broken ({error}). The old one is {broken}")

    def _read(self, query, *values):
        try:
            return self._run(query, *values)
        except sqlite3.Error as error:
            self._complain(error)
            return []

    def _complain(self, error):
        if self.problem is None:
            self.news.append(f"The job database does not work: {error}. Jobs run, but the disk has no record of them")
        self.problem = str(error)

    def save(self, number, record, own):
        """Keep a job. /run first: it is the newest after a crash."""
        if record["state"] not in ENDED:
            record = {**record, "log_tail": ""}  # The log itself has it, and many jobs can run.
        texts = json.dumps(record), json.dumps(own)
        write(self._live / f"{number}.json", '{"record": %s, "own": %s}' % texts, 0o600)
        self._unsaved[number] = (record["state"], record["kind"], record["ended_at"], *texts)
        self.flush()

    def flush(self):
        """Write to the disk what is not there yet."""
        for number, row in list(self._unsaved.items()):
            try:
                self._run("INSERT OR REPLACE INTO jobs VALUES (?, ?, ?, ?, ?, ?)", number, *row)
            except sqlite3.Error as error:
                self._complain(error)
                return
            del self._unsaved[number]
            if row[0] in ENDED:
                (self._live / f"{number}.json").unlink(missing_ok=True)
        self.problem = None

    def jobs(self):
        """All jobs that did not end, and the last 50 that did, as number -> (record, own)."""
        marks = ", ".join("?" * len(ENDED))
        rows = self._read(f"SELECT number, record, own FROM jobs WHERE state NOT IN ({marks}) UNION ALL SELECT * FROM "
                          f"(SELECT number, record, own FROM jobs WHERE state IN ({marks}) ORDER BY number DESC LIMIT 50)",
                          *ENDED, *ENDED)
        found = {number: (json.loads(record), json.loads(own)) for number, record, own in rows}
        for file in self._live.glob("*.json"):
            number, kept = int(file.stem), load(file)
            if not kept:
                continue
            if number not in found or kept["record"]["rev"] >= found[number][0]["rev"]:
                record, own = found[number] = (kept["record"], kept["own"])
                self._unsaved[number] = (record["state"], record["kind"], record["ended_at"], json.dumps(record), json.dumps(own))
        return found

    def last_number(self):
        """The highest number that a job ever had."""
        found = self._read("SELECT max(number) FROM jobs")
        return max([load(self._number) or 0, (found[0][0] or 0) if found else 0, *(int(file.stem) for file in self._live.glob("*.json"))])

    def keep_number(self, number):
        try:
            write(self._number, str(number))
        except OSError as error:
            self._complain(error)

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None

    def get(self, number):
        """(record, own) of a job, or (None, None)."""
        found = self._read("SELECT record, own FROM jobs WHERE number = ?", number)
        return tuple(map(json.loads, found[0])) if found else (None, None)

    def recent(self, states, limit):
        """Records in these states, newest first."""
        marks = ", ".join("?" * len(states))
        rows = self._read(f"SELECT record FROM jobs WHERE state IN ({marks}) ORDER BY number DESC LIMIT ?", *states, limit)
        return [json.loads(row[0]) for row in rows]

    def same_kind(self, kind):
        """Records of the last finished jobs of this kind, newest first."""
        rows = self._read("SELECT record FROM jobs WHERE kind = ? AND state = 'finished' "
                          "ORDER BY number DESC LIMIT 10", kind)
        return [json.loads(row[0]) for row in rows]
