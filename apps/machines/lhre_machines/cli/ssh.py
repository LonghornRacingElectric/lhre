"""From a laptop to a machine: `lhre` there does the work, over the person's own ssh.

ssh joins the words of a remote command with spaces, and a shell on the machine splits them again.
That loses quotes. So the remote command is always `lhre _there`, and all that a person typed goes
to it as one line of JSON on stdin. The answer is JSON too, one frame on each line:

  {"hello": 1}, {"job": ID}, {"out": TEXT}, {"err": TEXT}, {"exit": N}

Without the exit frame we could not tell a job that exits with 255 from a connection that broke.
"""

import base64
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from lhre_machines.cli.link import NoContact
from lhre_machines.cli.words import Refused

# The link counts as broken after 45 s without an answer, for example when the laptop slept.
OPTIONS = ["-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3"]
PATIENCE = 1800  # seconds without contact until a wait gives up


class Broke(NoContact):
    """The connection worked, and then ended before the command did."""

    def __init__(self, text, job):
        super().__init__(text)
        self.job = job


def packed(files):
    """Files for a request in JSON."""
    return [{"name": file["name"], "data": base64.b64encode(file["data"]).decode()} for file in files]


def _ssh():
    path = shutil.which("ssh")
    if not path:
        raise Refused("This computer has no ssh. lhre uses your ssh to reach the machine.")
    # Nobody can answer a question of ssh in the shell of an agent.
    return [path, *OPTIONS, *([] if sys.stdin and sys.stdin.isatty() else ["-o", "BatchMode=yes"])]


def call(machine, request):
    """Run one command on `machine`, print what it prints, and return its exit code."""
    greeted, job, noise = False, None, []
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen([*_ssh(), "-T", machine, "lhre", "_there"],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors)
        try:
            # An error here means that ssh ended. Its output says why.
            with contextlib.suppress(OSError):
                process.stdin.write(json.dumps(request).encode() + b"\n")
                process.stdin.flush()  # stays open: its end tells the other side that we left
            for line in process.stdout:
                frame = _frame(line)
                if frame is None:  # a greeting of the machine's shell, or an error
                    noise.append(line)
                    continue
                greeted = True
                job = frame.get("job", job)
                if "out" in frame:
                    print(frame["out"], end="", flush=True)
                if "err" in frame:
                    print(frame["err"], end="", file=sys.stderr, flush=True)
                if "exit" in frame:
                    return frame["exit"]
            code = process.wait()
        finally:
            process.kill()
            process.wait()
            process.stdout.close()
            with contextlib.suppress(OSError):  # what ssh did not read
                process.stdin.close()
        errors.seek(0)
        said = b"".join([*noise, errors.read()]).decode("utf-8", "replace").strip()
    if greeted:
        raise Broke(f"The connection to {machine} broke before the answer came. Look what your command did "
                    f"before you type it again: lhre jobs --all --on {machine}", job)
    if code == 127 or "not recognized" in said:
        raise NoContact(f"{machine} has no lhre command, so it takes no jobs from here. `lhre free` shows the machines.")
    what = f"No ssh connection to {machine}" if code == 255 else f"lhre on {machine} does not work"
    raise NoContact(f"{what}: {said or f'exit code {code}'}")


def _frame(line):
    try:
        frame = json.loads(line)
    except ValueError:
        return None
    return frame if isinstance(frame, dict) else None


def call_until_it_ends(machine, request, job=None, longest=None, flags=()):
    """As `call`, for a command that waits for a job. A broken connection starts again."""
    start = contact = time.monotonic()
    pause = 1
    while True:
        try:
            return call(machine, request)
        except Broke as broke:
            job = broke.job or job
            if not job:
                raise
            contact, pause = time.monotonic(), 1
        except NoContact as error:
            # The first call must work. A wrong name does not get better.
            if contact == start or time.monotonic() - contact > PATIENCE:
                raise
            if longest is not None and time.monotonic() - start >= longest:
                raise NoContact(f"{error} {job} goes on there.") from None
        time.sleep(pause)
        pause = min(30, pause * 2)
        left = [] if longest is None else ["--for", f"{max(1, start + longest - time.monotonic()):.0f}s"]
        request = {**request, "argv": ["wait", job, *left, *flags], "files": []}


def shell(machine, request):
    """`lhre shell` needs the terminal as stdin. So the request goes as one word that no shell changes."""
    word = base64.urlsafe_b64encode(json.dumps(request).encode()).decode()
    return subprocess.run([*_ssh(), "-t", machine, "lhre", "_there", word], check=False).returncode


def there(words, run):
    """The machine's side: run the command of the request. `run(request)` returns the exit code."""
    if words:
        return run(json.loads(base64.urlsafe_b64decode(words[0])))
    request = json.loads(sys.stdin.buffer.readline())
    request["files"] = [{**file, "data": base64.b64decode(file["data"])} for file in request["files"]]
    wire = sys.stdout

    def send(**frame):
        print(json.dumps(frame), file=wire, flush=True)

    def leave_with_the_caller():
        # Not sys.stdin: its lock stops Python at the exit while this thread reads.
        while os.read(0, 4096):
            pass
        os._exit(0)

    threading.Thread(target=leave_with_the_caller, daemon=True).start()
    send(hello=1)
    with contextlib.redirect_stdout(_Sender(send, "out")), contextlib.redirect_stderr(_Sender(send, "err")):
        code = run({**request, "filed": lambda job: send(job=job)})
    send(exit=code)
    return 0


class _Sender:
    """A file for print() that sends each text as a frame."""

    def __init__(self, send, kind):
        self._send, self._kind = send, kind

    def write(self, text):
        if text:
            self._send(**{self._kind: text})
        return len(text)

    def flush(self):
        """Each write is sent at once."""
