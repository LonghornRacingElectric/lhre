"""The commands of `lhre` on a machine. Each one asks agentd and prints the answer.

`request` holds what the caller's side found: `argv`, `person`, `tool`, `files` and `only_there`
(words of the command that are files on the laptop).
"""

import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

from lhre_machines import contract
from lhre_machines.cli import link, text, when, words
from lhre_machines.cli.link import ask
from lhre_machines.cli.words import Refused

NOT_DONE = 124  # as the command `timeout` does
STOPS = 40  # seconds. agentd kills after 30 what does not stop by itself
MOVED = 10  # seconds
INSTALL = "/opt/lhre/current/deploy/install.sh"
GOODBYE = 90  # seconds for the last record. The Orin sends each 30 s
TAILS = (2**16, 2**20)  # bytes from the end of a log. The second only if the first has not enough lines


def run(args, request):
    return COMMANDS[args.command](args, request)


def _print(args, record, lines):
    if args.json:
        print(json.dumps(record))
    else:
        print("\n".join(map(text.plain, lines)))


def _brief(job):
    """A job for --json. Without the log: an agent pays for each word that it reads."""
    return {key: value for key, value in job.items() if key != "log_tail"}


def _ask(op, args, request, call):
    """A call that changes something, so agentd must know who asks and why."""
    return ask(op, call, person=args.person or request["person"], why=args.why)


def _submission(args, request, now):
    """What run, adopt and shell have in common."""
    return {
        "title": " ".join(args.title.split()), "agent": args.agent, "tool": request["tool"], "refs": args.ref,
        "personal": args.personal, "production": args.production, "stop_at_end": args.stop_at_end,
        "needs": {"threads": args.threads, "memory": args.mem, "gpu": args.gpu, "exclusive": args.exclusive,
                  "spare": args.spare},
        "end": when.parse_end(args.ends, now) if args.ends else None,
    }


def _run(args, request):
    now = time.time()
    call = _submission(args, request, now)
    folder = pathlib.Path(args.folder or os.getcwd()).expanduser().absolute()
    if not folder.is_dir():
        raise Refused(f"The machine has no folder {folder}. -C takes a folder of the machine.")
    notes = []
    if request["files"]:
        folder = folder if args.folder else _new_folder()
        notes = _write(request["files"], folder, args.overwrite, request["argv"])
    command = [os.path.expanduser(word) if word.startswith("~/") else word for word in args.run]
    _check(command, folder, request)
    job = _ask("submit", args, request, {**call, "command": command, "cwd": str(folder), "env": dict(os.environ),
                                         "after": args.after, "now": args.now})
    if "filed" in request:
        request["filed"](job["id"])
    if not (args.json and args.wait):
        warning = text.unfiled(ask("status"), job["machine"])
        _print(args, _brief(job), [*text.filed(job, now, notes), *([warning] if warning else [])])
    if args.wait:
        return _end_of(job["id"], None, args)
    return text.exit_code(job) if job["ended_at"] is not None else 0


def _check(command, folder, request):
    """Refuse what would fail at its first second, when nobody looks any more."""
    missing = [word for word in request["only_there"] if not (folder / word).exists()]
    if missing:
        raise Refused(f"{missing[0]} is on your computer, but not in {folder} on the machine. Send it too.",
                      words.fixed(request["argv"], "--send", *missing))
    program = command[0]
    # A job also finds programs here. `ssh hil COMMAND` does not, because it reads no ~/.profile.
    own = [str(pathlib.Path.home() / name) for name in (".local/bin", "bin", ".cargo/bin")]
    if shutil.which(str(folder / program) if "/" in program else program, path=os.pathsep.join([*os.get_exec_path(), *own])):
        return
    if " " in program.strip():
        before = words.split(request["argv"])[0]
        raise Refused(f'The command is one word with spaces: "{program}". Take away the quotes around it.',
                      words.fixed([*before, "--", *shlex.split(program), *command[1:]]))
    raise Refused(f'The machine has no command "{program}". For shell words such as cd, && or a pipe, '
                  "write a script, or use: bash -c 'FIRST && SECOND'")


def _new_folder():
    parent = pathlib.Path.home() / "lhre-jobs" / "sent"
    parent.mkdir(parents=True, exist_ok=True)
    folder = pathlib.Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=parent))
    folder.chmod(0o755)  # a container reads it as another user
    return folder


def _write(files, folder, overwrite, argv):
    """Put the files of --send in `folder`. Returns what the person should know."""
    notes, ready = [], []
    for file in files:
        name, data = file["name"], file["data"]
        plain = data.removeprefix(b"\xef\xbb\xbf")
        script = plain.startswith(b"#!") or name.endswith((".sh", ".bash", ".py"))
        if script and plain.replace(b"\r\n", b"\n") != data:
            # bash takes the \r as a part of each command, and a mark before #! hides it.
            data = plain.replace(b"\r\n", b"\n")
            notes.append(f"Changed the Windows line endings of {name}.")
        if not _has(folder / name, data):
            ready.append((folder / name, data, 0o755 if script else 0o644))
    there = [path.name for path, _, _ in ready if os.path.lexists(path)]
    if there and not overwrite:
        raise Refused(f"{folder} has another {' and another '.join(there)}. --send does not replace a file without a word.",
                      words.fixed(argv, "--overwrite"))
    try:
        for path, data, mode in ready:
            _put(path, data, mode)
    except OSError as error:
        raise Refused(f"I cannot write {path}: {error.strerror}.") from None
    return notes


def _put(path, data, mode):
    """A new file and a rename: bash reads a script while it runs, so a running one must not change."""
    if path.exists():
        mode = path.stat().st_mode & 0o777  # a private file stays private
    file, part = tempfile.mkstemp(dir=path.parent, prefix=".lhre-")
    try:
        with os.fdopen(file, "wb") as out:
            out.write(data)
        os.chmod(part, mode)
        os.replace(part, path)
    except OSError:
        os.unlink(part)
        raise


def _has(path, data):
    """True if the machine has this file already, with the same content."""
    try:
        return path.is_file() and path.read_bytes() == data  # A pipe would never end.
    except OSError:
        return False


def _adopt(args, request):
    now = time.time()
    job = _ask("adopt", args, request, {**_submission(args, request, now), "pid": args.pid, "container": args.container})
    _print(args, _brief(job), [*text.filed(job, now), "Its exit code stays unknown, because lhre did not start it."])
    return 0


def _shell(args, request):
    job = _ask("shell", args, request, {**_submission(args, request, time.time()), "cwd": os.getcwd()})
    print(f"{job['id']}: all that you start in this shell belongs to this job. To end it, type exit.", flush=True)
    # systemd moves this process into the job a moment later. What starts before that stays outside.
    late = time.monotonic() + MOVED
    while pathlib.Path(job["cgroup"]).name not in pathlib.Path("/proc/self/cgroup").read_text(encoding="utf-8"):
        if time.monotonic() > late:
            raise Refused(f"systemd did not move this shell into {job['id']}. Try again.")
        time.sleep(0.01)
    program = os.environ.get("SHELL", "/bin/bash")
    os.execve(program, [program], {**os.environ, **job["env"], "PATH": f"{job['bin']}:{os.environ['PATH']}"})


def _wait(args, request):
    return _end_of(args.id, args.longest, args)


def _end_of(job_id, longest, args):
    job = link.wait(job_id, longest)
    now = time.time()
    if job["ended_at"] is None:
        _print(args, _brief(job), [text.not_ended(job, now)])
        return NOT_DONE
    _print(args, _brief(job), text.ended(job))
    return text.exit_code(job)


def _log(args, request):
    part = {}  # the last answer of agentd

    def read(offset):
        part.update(ask("log", {"id": args.id, "offset": offset}))
        # JSON writes a control character as letters, so there the text can stay as it is.
        return part["text"] if args.json else text.plain_lines(part["text"])

    def until_now(offset):
        read(-1)
        size = part["next"]  # the end as it is now, because a job can print faster than we read
        yield read(offset)
        while part["text"] and part["next"] < size:
            yield read(part["next"])

    def last_lines():
        # From the end: a log can have gigabytes, and agentd serves other people too.
        for length in TAILS:
            said = "".join(until_now(-length))
            if part["next"] <= length or said.count("\n") > args.lines:
                break
        else:
            print(f"These are less than {args.lines} lines: only the last 1 MB of the log. -n 0 shows all of it.", file=sys.stderr)
        return "".join(said.splitlines(keepends=True)[-args.lines:])

    def parts():
        if args.lines:
            yield last_lines()
        else:
            yield from until_now(0)
        while args.follow and not args.json and (part["text"] or not part["ended"]):
            if not part["text"]:
                time.sleep(1)
            yield read(part["next"])

    if args.json:
        said = "".join(parts())
        print(json.dumps({"id": args.id, "text": said, "ended": part["ended"]}))
        return 0
    for said in parts():
        print(said, end="", flush=True)
    return 0


def _show(args, request):
    job = ask("get", {"id": args.id})
    _print(args, job, text.show(job, time.time()))
    return 0


def _free(args, request):
    status = ask("status")
    if args.on:
        status["machines"] = [machine for machine in status["machines"] if machine["name"] == args.on]
    machines = [{key: value for key, value in machine.items() if key != "spark"} for machine in status["machines"]]
    _print(args, {"machines": machines}, text.free(status, time.time()))
    return 0


def _jobs(args, request):
    now = time.time()
    jobs = [job for job in ask("status")["jobs"]
            if (args.all or job["state"] in contract.ACTIVE) and args.on in (None, job["machine"])]
    _print(args, {"jobs": [_brief(job) for job in jobs]}, text.jobs(jobs, now) if jobs else ["No jobs."])
    return 0


def _stop(args, request):
    _ask("stop", args, request, {"id": args.id})
    job = link.wait(args.id, STOPS)
    if job["ended_at"] is None:
        raise link.NoContact(f"{args.id} got the order to stop, and is still {job['state']} after {STOPS} s. "
                             f"Look again: lhre show {args.id}")
    _print(args, _brief(job), text.ended(job)[:1])
    return 0


def _pause_or_resume(args, request):
    if not words.JOB_ID.fullmatch(args.id):
        return _mark(args, request)
    job = _ask(args.command, args, request, {"id": args.id})
    _print(args, _brief(job), [f"{job['id']} {'is frozen' if args.command == 'pause' else 'goes on'}: {args.why}."])
    return 0


def _end(args, request):
    now = time.time()
    job = _ask("set_end", args, request, {"id": args.id, "end": when.parse_end(args.ends, now), "stop_at_end": args.stop_at_end})
    _print(args, _brief(job), [f"{job['id']} {when.end(job['end'], now)}."])
    return 0


def _mark(args, request):
    """close, open, reserve, and pause or resume of a machine."""
    now = time.time()
    state = {"close": "closed", "open": "open", "reserve": "reserved", "pause": "paused", "resume": "open"}[args.command]
    if getattr(args, "exclusive", False):
        state = "exclusive"
    end = when.parse_end(args.ends, now) if getattr(args, "ends", None) else {"kind": None, "high": None}
    mark = _ask("mark", args, request, {"machine": getattr(args, "machine", None) or args.id, "state": state,
                                        "until_at": end["high"], "until_kind": end["kind"]})
    until = f" until {when.moment(mark['until_at'], now)}" if mark["until_at"] else ""
    _print(args, mark, [f"{mark['machine']} is {mark['state']}{until}. {mark['person']}: {mark['reason']}"])
    return 0


def _leave(args, request):
    """Each step can come again. So Ctrl-C leaves the machine closed, and the next `lhre leave` goes on from there."""
    sudo = [] if os.geteuid() == 0 else ["sudo"]
    if sudo and subprocess.run(["sudo", "-n", "true"], stdin=subprocess.DEVNULL, capture_output=True, check=False).returncode:
        # Ask now, and not in some hours when the last job ends.
        if not sys.stdin.isatty() or subprocess.run(["sudo", "-v"], check=False).returncode:
            raise Refused("To leave, lhre needs sudo, and sudo wants a password. Nothing happened.",
                          hint="Type the same command in a terminal on the machine itself.")
    _ask("leave", args, request, {"now": args.now})
    while runs := _still_runs():
        if not args.json:
            print("\n".join(map(text.plain, ["No job starts here any more. These still run:", *text.jobs(runs, time.time())])), flush=True)
        link.wait(runs[0]["id"])
    left = subprocess.Popen([*sudo, "sh", INSTALL, "leave"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    said = []
    for line in left.stdout:
        said.append(line)
        if not args.json:
            print(text.plain_lines(line), end="", flush=True)
    if left.wait():
        raise Refused(f"The machine is closed, but lhre is not removed: {text.plain(said[-1]) if said else 'sudo did not work'}",
                      hint="Type the same command again.")
    if args.json:
        print(json.dumps({"left": True, "text": "".join(said)}))
    return 0


def _still_runs():
    """The jobs that run on this machine. Refused if somebody opened it again."""
    status = ask("status")
    mark = next(machine["mark"] for machine in status["machines"] if machine["name"] == status["machine"])
    if not mark["leaves"] and not mark["job"]:
        raise Refused(f"{status['machine']} does not leave any more. It is {mark['state']}. {mark['person']}: {mark['reason']}")
    return [job for job in status["jobs"] if job["machine"] == status["machine"] and job["state"] in contract.ACTIVE]


def say_goodbye():
    """For install.sh, as root: agentd sends the last record, and the server ends the token of this machine."""
    end = time.monotonic() + GOODBYE
    while True:
        found = ask("leave")
        if not found["left"]:
            raise Refused(f"These still run: {', '.join(found['runs'])}." if found["runs"] else "Only root can do this.")
        if found["told"]:
            print("The server knows that this machine has left.")
            return 0
        if time.monotonic() > end:
            raise link.NoContact("The server did not take the last record.")
        time.sleep(1)


COMMANDS = {"free": _free, "run": _run, "wait": _wait, "log": _log, "show": _show, "jobs": _jobs, "stop": _stop,
            "pause": _pause_or_resume, "resume": _pause_or_resume, "end": _end, "adopt": _adopt, "shell": _shell,
            "close": _mark, "open": _mark, "reserve": _mark, "leave": _leave}
