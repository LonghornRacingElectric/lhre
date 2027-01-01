"""Installs the machines tool on a computer, over ssh.

    python apps/machines/deploy/deploy.py hil                    # a machine
    python apps/machines/deploy/deploy.py telem-server --server  # the site and the bot
    python apps/machines/deploy/deploy.py hil --join --role "Simulation"  # a new machine
    python apps/machines/deploy/deploy.py hil --remove

It installs the commit that is checked out. It refuses changes that are not in a commit, because the
site shows the commit of each machine.
"""

import argparse
import gzip
import io
import json
import pathlib
import re
import subprocess
import sys
import tarfile

APP = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from lhre_machines import contract  # noqa: E402
from lhre_machines.cli import when  # noqa: E402

# The remote side unpacks into a temporary folder and runs install.sh from there.
REMOTE = 'd=$(mktemp -d) && tar -xz -C "$d" && sudo sh "$d/deploy/install.sh" {words}; r=$?; rm -rf "$d"; exit $r'
SERVER = "telem-server"  # the computer with the site and its database, as ssh knows it
ADD = "sudo -u lhre-server PYTHONPATH=/opt/lhre/current PYTHONDONTWRITEBYTECODE=1 python3 -P -m lhre_machines.server add {name} {sha256}"


def git(*words, **options):
    return subprocess.run(["git", "-C", str(APP), *words], check=True, capture_output=True, **options).stdout


def archive(files=None):
    """The commit, and more files for the folder `join`. So no name of a person is on a command line."""
    # Without the option, git on Windows gives the archive Windows line ends.
    packed = io.BytesIO(git("-c", "core.autocrlf=false", "archive", "--format=tar", "HEAD", "lhre_machines", "deploy"))
    with tarfile.open(fileobj=packed, mode="a") as tar:
        for name, text in (files or {}).items():
            file = tarfile.TarInfo(f"join/{name}")
            file.size = len(text.encode())
            tar.addfile(file, io.BytesIO(text.encode()))
    return gzip.compress(packed.getvalue())


def ask(host, command, data=b""):
    """What a command on another computer prints, as {first word: the rest}. It ends this program if the command fails."""
    done = subprocess.run(["ssh", host, command], input=data, stdout=subprocess.PIPE, check=False)
    if done.returncode:
        sys.exit(f"{done.stdout.decode(errors='replace')}{host} did not do its part, so nothing joined. Repair it, and type the same command again.")
    return dict(line.split(" ", 1) for line in done.stdout.decode(errors="replace").splitlines() if " " in line)


def config(args, server):
    """The text of machine.toml. Its texts, lists and numbers look the same in JSON."""
    parts = {"": {"name": args.host, "role": args.role, "takes_jobs": True, "interval": 10, "server": server, "services": args.services},
             "caps": {"max_threads": args.threads, "max_memory": args.memory}, "people": dict(args.people)}
    lines = ["# From `deploy.py --join`. apps/machines/deploy/README.md has each key."]
    for part, values in parts.items():
        found = [f"{name if name.isidentifier() else json.dumps(name)} = {json.dumps(value, ensure_ascii=False)}" for name, value in values.items() if value]
        lines += ["", f"[{part}]"] if part and found else []
        lines += found
    return "\n".join(lines) + "\n"


def join(args, commit):
    """Add a new machine. Its token stays there, and the server gets only the SHA-256. Each step can come again."""
    contract.check_name(args.host)
    here = ask(args.host, REMOTE.format(words="token"), archive())
    if here.get("name", args.host) != args.host:
        sys.exit(f"This computer is {here['name']} already.")
    new = "name" not in here
    if new and not args.role:
        sys.exit(f'Say in one line what {args.host} is for: --role "Simulation"')
    if not new and (args.role or args.threads or args.memory or args.services or args.people):
        print(f"{args.host} has a config already, and it stays as it is. Change it there: /etc/lhre/machine.toml", file=sys.stderr)
    if not re.fullmatch("[0-9a-f]{64}", here.get("sha256", "")):
        sys.exit(f"{args.host} did not say the SHA-256 of its token.")
    there = ask(SERVER, ADD.format(name=args.host, sha256=here["sha256"]))
    return archive({"machine.toml": config(args, there["server"]), "last-number": there["last-number"]} if new else None)


def one_line(text):
    if not text.strip() or not text.isprintable():
        raise argparse.ArgumentTypeError("this is not one line of text")
    return text


def person(text):
    login, _, name = one_line(text).partition("=")
    if not login or not name:
        raise argparse.ArgumentTypeError(f'"{text}" is not LOGIN=NAME, such as "ada@example.org=Ada Park"')
    return login, name


def count(text):
    if not text.isdecimal() or int(text) == 0:
        raise argparse.ArgumentTypeError(f'"{text}" is not a number of threads')
    return int(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("host", help="a name that `ssh` knows")
    parser.add_argument("--server", action="store_true", help="the site and the bot, not the collector")
    parser.add_argument("--remove", action="store_true")
    parser.add_argument("--join", action="store_true", help="a new machine. Make its token and its config, and tell the server")
    new = parser.add_argument_group("for the config of a new machine, with --join")
    new.add_argument("--role", type=one_line, metavar="TEXT", help="one line on what it is for")
    new.add_argument("--threads", type=count, metavar="N", help="the most for all jobs together. Else all that it has")
    new.add_argument("--memory", type=when.parse_size, metavar="SIZE", help="the same for the memory, such as 16G")
    new.add_argument("--services", nargs="+", type=one_line, metavar="NAME", help="services and containers that are not unfiled work")
    new.add_argument("--people", nargs="+", default=[], type=person, metavar="LOGIN=NAME", help="a Tailscale login or the fingerprint of an ssh key, and who it is")
    args = parser.parse_args()
    if args.join and (args.server or args.remove):
        parser.error("--join goes with neither --server nor --remove")
    role = "server" if args.server else "machine"
    if changed := git("status", "--porcelain", "--", ".", text=True).strip():
        sys.exit(f"Commit these first:\n{changed}")
    commit = git("rev-parse", "--short=8", "HEAD", text=True).strip()
    words = f"remove-{role}" if args.remove else f"{role} {commit}"
    try:
        packed = join(args, commit) if args.join else archive()
    except contract.Invalid as error:
        sys.exit(f"{error}.")
    sys.exit(subprocess.run(["ssh", args.host, REMOTE.format(words=words)], input=packed, check=False).returncode)


if __name__ == "__main__":
    main()
