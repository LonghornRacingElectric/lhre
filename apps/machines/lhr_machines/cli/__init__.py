"""The `lhr` command: start, wait for, read and stop work on the team's machines. README.md has the details.

On a machine (machine.py) it talks to agentd. On a laptop (laptop.py) it runs `lhr` on the machine over ssh.
"""

import json
import sys

from lhr_machines.cli import laptop, link, machine, ssh, words
from lhr_machines.contract import Invalid

WRONG, NO_CONTACT = 2, 255  # exit codes. words.AFTER explains all of them


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_there"]:
        return ssh.there(argv[1:], _from_laptop)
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
        lines = [f"lhr: {text}", *([f"Type: {fix}"] if fix else []), *([hint] if hint else [])]
        print("\n".join(lines), file=sys.stderr)
    return code
