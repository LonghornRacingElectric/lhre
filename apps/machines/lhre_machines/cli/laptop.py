"""The `lhre` command on a computer that is not a team machine: find the machine, and run `lhre` there.

Only this side knows the person's saved name, the tool that calls, and the files of --send.
"""

import contextlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

from lhre_machines import contract
from lhre_machines.cli import choose, link, ssh, words
from lhre_machines.cli.link import NoContact
from lhre_machines.cli.words import Refused

# The machines that can answer for all the others, in the order to ask them.
HUBS = ("hil", "telem-server", "jet-sone")

# A variable that each tool sets for the commands it runs. Claude Code is last, because it can start the others.
TOOLS = (("CODEX_THREAD_ID", "Codex"), ("CODEX_SANDBOX", "Codex"), ("GEMINI_CLI", "Gemini CLI"),
         ("OPENCODE", "OpenCode"), ("CURSOR_AGENT", "Cursor"), ("CLAUDECODE", "Claude Code"))

SEND_LIMIT = 50_000_000  # bytes


def tool():
    return next((name for variable, name in TOOLS if os.environ.get(variable)), None)


def _name_file():
    return pathlib.Path.home() / ".config" / "lhre" / "me"


def _saved_name():
    with contextlib.suppress(FileNotFoundError):
        return _name_file().read_text(encoding="utf-8").strip() or None
    return None


def me(args):
    """Save or show the name for the jobs of this computer."""
    if link.on_machine():
        raise Refused("Many people share the login of this machine, so it saves no name. It finds you from your "
                      "ssh connection. For another name, add --for NAME to the command.")
    if args.name is not None:
        name = " ".join(args.name.split())
        if not name:
            raise Refused("The name is empty.", "lhre me 'FIRST LAST'")
        _name_file().parent.mkdir(parents=True, exist_ok=True)
        _name_file().write_text(name + "\n", encoding="utf-8")
    name = _saved_name()
    if args.json:
        print(json.dumps({"person": name}))
    elif name:
        print(f"Jobs that you file from this computer are for {name}.")
    else:
        print("No name is saved here, so the machine finds you from your ssh connection. To save one: lhre me 'FIRST LAST'")
    return 0


def run(args, request, target):
    """Run the command on `target`, or on a machine that can answer. Returns its exit code."""
    request |= {"person": _saved_name(), "argv": _as_typed(request["argv"]),
                "files": ssh.packed(read(getattr(args, "send", [])))}
    if args.command == "run":
        _refuse_paths_of_windows(request["argv"])
        request["only_there"] = [word for word in args.run if pathlib.Path(word).is_file()]
    if target == words.ANY:
        target = _first_free(args)
        request["argv"] = words.on(request["argv"], target)
    if target is None:
        about = getattr(args, "machine", None) or getattr(args, "id", None)
        if args.command in ("free", "jobs") or about:
            return _any_hub(request, [about] if about in HUBS else HUBS)
        first, *rest = request["argv"]
        if args.command == "leave":  # Never with the name of a real machine in the example.
            raise Refused("Say which machine leaves.", words.fixed([first, "MACHINE", *rest]))
        raise Refused("Say on which machine. `lhre free` shows what is free.", words.fixed([first, "--on", "hil", *rest]))
    if args.command == "shell":
        return ssh.shell(target, request)
    if args.command == "wait" or (args.command == "run" and args.wait):
        return ssh.call_until_it_ends(target, request, job=getattr(args, "id", None),
                                      longest=getattr(args, "longest", None), flags=["--json"] if args.json else [])
    return ssh.call(target, request)


def _first_free(args):
    """The machine where this job starts first. It says which one and why."""
    if link.on_machine():
        raise Refused("--on any works only on your own computer, because a machine does not reach the others.",
                      hint="`lhre free` shows what is free.")
    name, why = choose.choose(*_look(), {"threads": args.threads, "memory": args.mem, "gpu": args.gpu,
                                         "exclusive": args.exclusive, "spare": args.spare})
    print(f"lhre takes {name}: {why}.", file=sys.stderr)
    return name


def _look():
    """All machines and all active jobs, as one of the hubs knows them."""
    problems = []
    for hub in HUBS:
        try:
            return _read(hub, "free")["machines"], _read(hub, "jobs")["jobs"]
        except NoContact as error:
            problems.append(str(error))
    raise NoContact("\n".join(problems))


def _read(hub, command):
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        code = ssh.call(hub, {"argv": [command, "--json"], "person": None, "tool": None, "files": [], "only_there": []})
    answer = json.loads(said.getvalue())
    if code:
        raise NoContact(f"{hub}: {answer['error']}")
    return answer


def _any_hub(request, hubs):
    problems = []
    for hub in hubs:
        try:
            return ssh.call(hub, request)
        except ssh.Broke:
            raise  # it may have done its work
        except NoContact as error:
            problems.append(str(error))
    raise NoContact("\n".join(problems))


def _as_typed(argv):
    """The words before the shell of this computer changed them for its own folders.

    Git Bash makes C:/Program Files/Git/data/x of /data/x, and each shell writes our home for ~.
    """
    changes = [(pathlib.Path.home().as_posix() + "/", "~/")]
    if "MSYSTEM" in os.environ and shutil.which("cygpath"):
        root = subprocess.run(["cygpath", "-m", "/"], capture_output=True, text=True, check=True).stdout.strip()
        changes.append((root.rstrip("/") + "/", "/"))
    for ours, typed in changes:
        argv = [re.sub(rf"^(--?[\w-]+=)?{re.escape(ours)}", lambda m, typed=typed: (m[1] or "") + typed, word) for word in argv]
    return argv


def _refuse_paths_of_windows(argv):
    args = words.parse(argv)
    for word in [args.folder or "", *args.run]:
        if re.search(r"(^|=)[A-Za-z]:[\\/]", word):
            raise Refused(f"{word} is a path of this computer, and the machine does not have it. To copy a file, use "
                          "--send. If you typed /tmp/x or /c/x, Git Bash changed it: put MSYS_NO_PATHCONV=1 before lhre.")


def read(paths):
    """The files of --send: a name and the bytes of each."""
    files = []
    for path in map(pathlib.Path, paths):
        if path.is_dir():
            raise Refused(f"{path} is a folder, and --send copies files. Copy a folder with rsync or git, then use -C.")
        try:
            files.append({"name": path.name, "data": path.read_bytes()})
        except OSError as error:
            raise Refused(f"I cannot read {path}: {error.strerror}.") from None
    names = [file["name"] for file in files]
    if len(set(names)) < len(names):
        raise Refused("Two files of --send have the same name, and they go to one folder.")
    if sum(len(file["data"]) for file in files) > SEND_LIMIT:
        raise Refused(f"--send copies at most {contract.size(SEND_LIMIT)}. Copy large files with rsync, then use -C.")
    return files
