"""Installs the machines tool on a computer, over ssh.

    python apps/machines/deploy/deploy.py hil                    # a machine
    python apps/machines/deploy/deploy.py telem-server --server  # the site and the bot
    python apps/machines/deploy/deploy.py hil --remove

It installs the commit that is checked out. It refuses changes that are not in a commit, because the
site shows the commit of each machine.
"""

import argparse
import pathlib
import subprocess
import sys

APP = pathlib.Path(__file__).resolve().parents[1]
# The remote side unpacks into a temporary folder and runs install.sh from there.
REMOTE = 'd=$(mktemp -d) && tar -xz -C "$d" && sudo sh "$d/deploy/install.sh" {words}; r=$?; rm -rf "$d"; exit $r'


def git(*words, **options):
    return subprocess.run(["git", "-C", str(APP), *words], check=True, capture_output=True, **options).stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("host", help="a name that `ssh` knows")
    parser.add_argument("--server", action="store_true", help="the site and the bot, not the collector")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args()
    role = "server" if args.server else "machine"
    if changed := git("status", "--porcelain", "--", ".", text=True).strip():
        sys.exit(f"Commit these first:\n{changed}")
    commit = git("rev-parse", "--short=8", "HEAD", text=True).strip()
    words = f"remove-{role}" if args.remove else f"{role} {commit}"
    # Without the option, git on Windows gives the archive Windows line ends.
    archive = git("-c", "core.autocrlf=false", "archive", "--format=tar.gz", "HEAD", "lhre_machines", "deploy")
    sys.exit(subprocess.run(["ssh", args.host, REMOTE.format(words=words)], input=archive, check=False).returncode)


if __name__ == "__main__":
    main()
