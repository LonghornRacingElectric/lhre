"""The `lhre` command: start, wait for, read and stop work on the team's machines. README.md has the details.

On a machine (machine.py) it talks to agentd. On a laptop (laptop.py) it runs `lhre` on the machine over ssh.
"""

import json
import sys

from lhre_machines.cli import laptop, link, machine, ssh, words
from lhre_machines.cli.text import plain, plain_lines
from lhre_machines.contract import Invalid

WRONG, NO_CONTACT = 2, 255  # exit codes. words.AFTER explains all of them


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_there"]:
        return ssh.there(argv[1:], _from_laptop)
    if argv[:1] == ["_left"]:
        return _with_errors(argv, machine.say_goodbye)
    return _with_errors(argv, lambda: _start(argv))


def _start(argv):
    args = words.parse(argv)
    if args.command == "me":
        return laptop.me(args)
    request = {"argv": argv, "person": None, "tool": laptop.tool(), "files": [], "only_there": []}
    target = words.target(args)
    if link.on_machine() and (target is None or target == link.ask("status")["machine"]):
        return machine.run(args, {**request, "files": laptop.read(getattr(args, "send", []))})
    return laptop.run(args, request, target)


def _from_laptop(request):
    """The machine's side of ssh."""
    return _with_errors(request["argv"], lambda: machine.run(words.parse(request["argv"]), request))


def _with_errors(argv, run):
    """Run it, and print what went wrong. Returns the exit code."""
    try:
        return run()
    except KeyboardInterrupt:
        return 130
    except words.Refused as error:
        code, text, fix, hint = WRONG, error.text, error.fix, error.hint
    except Invalid as error:
        code, text, fix, hint = WRONG, str(error), None, None
    except link.NoContact as error:
        code, text, fix, hint = NO_CONTACT, str(error), None, None
    if "--json" in words.split(argv)[0]:
        print(json.dumps({"error": text, "fix": fix, "hint": hint}))
    else:
        # An error of agentd can have words of another person, so it stays one line. One of ssh can have more.
        print(f"lhre: {plain(text) if code == WRONG else plain_lines(text)}", file=sys.stderr)
        for line in (fix and f"Type: {plain_lines(fix)}", hint and plain(hint)):
            if line:
                print(line, file=sys.stderr)
    return code
