#!/usr/bin/python3 -IS
"""The first program of a job. It runs as the person's Linux user, and then becomes the command.

`agentd` copies this file to /var/lib/lhre/lib/job-start, so an update of the tool never touches a job.
"""

import errno
import json
import os
import re
import signal
import subprocess
import sys

LOG_IN_MEMORY = 20 * 10**6  # bytes. All jobs of a Linux user share the memory for this
# These die with the ssh session of the caller. A job lives longer.
SESSION = re.compile(r"SSH_.*|XDG_RUNTIME_DIR|XDG_SESSION_.*|DBUS_SESSION_BUS_ADDRESS|OLDPWD|_")


def environment(start):
    """The caller's variables, and the PATH of a login shell with our `docker` first."""
    env = {k: v for k, v in start["env"].items() if not SESSION.fullmatch(k)}
    env.update(start["set"])
    path = [p for p in env.get("PATH", os.defpath).split(":") if p and p != start["bin"]]
    # `ssh hil COMMAND` does not read ~/.profile, which adds these.
    own = [f"{env['HOME']}/{name}" for name in (".local/bin", "bin", ".cargo/bin")]
    env["PATH"] = ":".join([start["bin"], *(p for p in own if p not in path and os.path.isdir(p)), *path])
    return env


def open_log(places):
    """The log in the job's folder. On a full disk, in memory: the job must start anyway."""
    for place in places:
        try:
            os.makedirs(place, exist_ok=True)
            log = os.open(f"{place}/log.txt", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
            return log if place == places[0] else keep_short(log)
        except OSError as error:
            print(f"lhre: no log in {place}: {error}", file=sys.stderr, flush=True)
    raise SystemExit(1)


def keep_short(log):
    """A pipe to the log in memory, so that the log never has more than `LOG_IN_MEMORY` bytes."""
    out, into = os.pipe()
    if child := os.fork():
        os.waitpid(child, 0)
        os.close(out)
        return into
    try:
        # A second fork, because the command could wait for all its children.
        if not os.fork():
            os.close(into)
            _copy(out, log)
    finally:
        os._exit(0)  # Never go on from here: that would be the command, a second time.


def _copy(out, log):
    """Until the last process of the job ends. When the log is full, it begins again: its last lines say the most."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # A stop goes to all, and the job can still print after it.
    size = 0
    while data := os.read(out, 65536):
        if size + len(data) > LOG_IN_MEMORY:
            os.ftruncate(log, 0)
            data, size = b"lhre: The disk is full, and the log in memory too. It begins again here.\n" + data, 0
        size += len(data)
        try:
            os.write(log, data)
        except OSError:
            pass  # There is no memory either. The job goes on without a log.


def commit():
    """The commit of the folder, or an empty text. It runs here, and not in agentd, which is root."""
    try:
        return subprocess.run(["git", "rev-parse", "--short=8", "HEAD"], check=False, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.strip()
    except FileNotFoundError:
        return ""


def main(folder):
    # Only one start can win this rename. So a job can never run twice.
    os.rename(f"{folder}/start.json", f"{folder}/taken.json")
    with open(f"{folder}/taken.json", encoding="utf-8") as file:
        start = json.load(file)
    os.unlink(f"{folder}/taken.json")
    with open(f"{folder}/pid", "w", encoding="ascii") as file:
        file.write(str(os.getpid()))  # It stays the same when this program becomes the command.
    os.umask(start["umask"])
    log = open_log([start["set"]["LHRE_OUT"], folder])
    os.dup2(log, 1)
    os.dup2(log, 2)
    if start["try"] > 1:
        print(f"\nlhre: try {start['try']}. It starts from the beginning.", flush=True)
    env, command = environment(start), start["command"]
    # Python ignores these two, and the command would inherit that: `yes | head -1` must end.
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
    try:
        os.chdir(start["cwd"])
        with open(f"{folder}/commit", "w", encoding="utf-8") as file:
            file.write(commit())
        try:
            os.execvpe(command[0], command, env)
        except OSError as error:
            if error.errno != errno.ENOEXEC:
                raise
            os.execve("/bin/sh", ["/bin/sh", *command], env)  # A script without `#!`, as in a shell.
    except OSError as error:
        print(f"lhre: {error.strerror}: {error.filename or command[0]}", file=sys.stderr, flush=True)
        return 127 if error.errno == errno.ENOENT else 126  # As a shell does.


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
