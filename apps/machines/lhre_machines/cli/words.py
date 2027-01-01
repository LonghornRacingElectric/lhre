"""The words of the `lhre` command: what a person can type, and what we say when it is not right.

An error shows the same command again, correct. An agent reads that and goes on.
"""

import argparse
import os
import re
import shlex

from lhre_machines.contract import Invalid
from lhre_machines.cli import when

JOB_ID = re.compile(r"(\w[\w.-]*)-(\d+)")
MACHINE = re.compile(r"\w[\w.-]*")
ANY = "any"  # for --on: the machine where the job starts first

ABOUT = """\
Run work on the team's machines, and see what runs there.

  lhre free                                       where can I run something now?
  lhre run --on hil -m "WHY, #ISSUE" -- COMMAND   start it, or put it in line
  lhre run --on any -m "WHY, #ISSUE" -- COMMAND   the same, where it starts first
  lhre wait hil-430                               return when it ends, with its exit code

`lhre run` keeps the work alive after you leave, saves what it prints, and shows the team whose it is.
On the machine itself, leave out --on."""

AFTER = """\
exit codes:
  0    the job finished (lhre wait), or the command did its work
  124  the job still runs, and the time of `lhre wait --for` is over
  255  no contact with the machine. A job that runs there goes on
  2    the command was not right, or was refused. Nothing happened
  other: the exit code of the job. 1 if it was stopped or lost, or if some of its runs failed

`lhre COMMAND --help` shows the flags of one command. --json works with each command."""

ENDS = '--ends "Jan 4 18:00", 20:00, +3h, "~Jan 4" (about), or never with --why. Austin time'

# Flags that people know from other tools, and ours.
OTHER_TOOLS = {"-t": "--ends +1h", "--time": "--ends +1h", "--quiet": "--exclusive --ends +1h",
               "--reason": "--why TEXT", "-n": "-c THREADS", "--cpus": "-c THREADS", "--name": "-m TEXT"}


class Refused(Exception):
    """The command does not run. `text` says why. `fix` is the command to type instead, `hint` is other help."""

    def __init__(self, text, fix=None, hint=None):
        super().__init__(text)
        self.text, self.fix, self.hint = text, fix, hint


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused(f"{message[0].upper()}{message[1:]}. See: {self.prog} --help")


def _checked(parse):
    """argparse shows its own text for a ValueError, so our text needs its exception."""
    def convert(text):
        try:
            return parse(text)
        except Invalid as error:
            raise argparse.ArgumentTypeError(str(error)) from None
    return convert


def _matching(pattern, text_if_not):
    def convert(text):
        if not pattern.fullmatch(text):
            raise argparse.ArgumentTypeError(text_if_not.format(text))
        return text
    return convert


_machine = _matching(MACHINE, '"{}" is not the name of a machine. `lhre free` shows the names')
_job = _matching(JOB_ID, '"{}" is not a job. Type the full name, for example hil-430. `lhre jobs` shows them')


def _threads(text):
    if not text.isdecimal() or int(text) == 0:
        raise argparse.ArgumentTypeError(f'"{text}" is not a number of threads. Type for example 8')
    return int(text)


def _count(text):
    if not text.isdecimal():
        raise argparse.ArgumentTypeError(f'"{text}" is not a number of lines')
    return int(text)


def _ref(text):
    if not re.fullmatch(r"#?\d+", text):
        raise argparse.ArgumentTypeError(f'"{text}" is not an issue or a pull request. Type for example "#577"')
    return f"#{text.lstrip('#')}"


def _parser():
    top = _Parser(prog="lhre", description=ABOUT, epilog=AFTER, allow_abbrev=False,
                  formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = top.add_subparsers(dest="command", metavar="COMMAND", title="commands", required=True)

    def command(name, text, example, details=""):
        new = commands.add_parser(name, help=text, allow_abbrev=False, epilog=f"example:\n  {example}",
                                  description=f"{text[0].upper()}{text[1:]}.{details and ' '}{details}",
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
        new.add_argument("--json", action="store_true", help="print the record as JSON")
        new.add_argument("--on", metavar="MACHINE", type=_machine, help="the machine, when you are not on it. `any` for `lhre run`: where it starts first")
        return new

    def who(new):
        new.add_argument("--for", dest="person", metavar="NAME", help="the person that you act for. Else the name of `lhre me`, or your ssh login")

    def why(new, text="the reason. The team reads it"):
        new.add_argument("--why", "-m", dest="why", metavar="TEXT", help=text)

    def ends(new, *other):
        new.add_argument("--ends", *other, dest="ends", metavar="WHEN", help=ENDS[7:])

    def job(new, title):
        new.add_argument("-m", dest="title", metavar="TEXT", help=title)
        who(new)
        new.add_argument("--agent", metavar="NAME", help="a short name, if the person has more than one agent")
        new.add_argument("-c", "--threads", type=_threads, metavar="N",
                         help="threads that it uses. Else as the last job with this command, or a quarter of the machine")
        new.add_argument("--mem", "--memory", type=_checked(when.parse_size), metavar="SIZE", help="memory, such as 16G. Else as the last job with this command, or a quarter")
        new.add_argument("--gpu", action="store_true", help="it uses the GPU")
        ends(new)
        new.add_argument("--stop-at-end", action="store_true", help="stop it at --ends. Else it goes on, and you get a reminder")
        new.add_argument("--personal", action="store_true", help="not for the team. Needs --ends")
        new.add_argument("--exclusive", action="store_true",
                         help="no other job runs at the same time, for example for a timing run. Needs --ends")
        new.add_argument("--spare", action="store_true", help="lowest priority. Never makes another job wait")
        new.add_argument("--ref", action="append", default=[], type=_ref, metavar="#N",
                         help="an issue or a pull request. #N in -m counts too")
        new.add_argument("--production", action="store_true",
                         help="for the telemetry server, which has live services. At most 12 threads and 16 GB")
        new.add_argument("--why", metavar="TEXT", help="the reason for --now or --ends never")

    new = command("free", "where can I run something now", "lhre free")

    new = command("run", "start a command on a machine, or put it in line",
                  'lhre run --on hil -m "Crash cases with the new lock, #577" -c 48 --send again2.sh -- bash again2.sh',
                  "It goes on when you leave.\nThe command comes after --.\n"
                  "All that it starts ends with it, also a container with -d. So never start or update a service with lhre.")
    job(new, "why you run it, one line. Required. The team reads it")
    new.add_argument("-C", dest="folder", metavar="DIR", help="start in this folder of the machine. Else in your home there, or where you are")
    new.add_argument("--send", nargs="+", action="extend", default=[], metavar="FILE",
                     help="copy files of this computer to a new folder on the machine, and start there. With -C, to that folder")
    new.add_argument("--overwrite", action="store_true", help="--send with -C may replace files that are there")
    new.add_argument("--after", action="append", default=[], type=_job, metavar="ID", help="wait until this job has ended")
    new.add_argument("--now", action="store_true", help="skip the line. Needs --why")
    new.add_argument("--wait", action="store_true", help="wait for the end too, as `lhre wait` does")

    new = command("wait", "return when a job ends, with its exit code", "lhre wait hil-430 --for 9m",
                  "It prints nothing until then.")
    new.add_argument("id", type=_job, metavar="ID")
    new.add_argument("--for", dest="longest", type=_checked(when.parse_duration), metavar="9m",
                     help="return after this time at the latest, with one line and exit code 124")

    new = command("log", "what a job printed", "lhre log hil-430 -f")
    new.add_argument("id", type=_job, metavar="ID")
    new.add_argument("-f", "--follow", action="store_true", help="go on until the job ends")
    new.add_argument("-n", "--lines", type=_count, default=40, metavar="N", help="the last N lines (40), also before -f. 0 is all")

    new = command("show", "all about one job", "lhre show hil-430")
    new.add_argument("id", type=_job, metavar="ID")

    new = command("jobs", "the jobs on all machines", "lhre jobs --all")
    new.add_argument("--all", action="store_true", help="also jobs that ended in the last 24 hours")

    for name, text, example in [
        ("stop", "stop a job, with all its processes and containers", 'lhre stop hil-430 --why "wrong branch"'),
        ("pause", "freeze a job. With a machine: start nothing new there", 'lhre pause hil-430 --why "timing run first"'),
        ("resume", "let a frozen job or a paused machine go on", 'lhre resume hil-430 --why "timing run is done"'),
    ]:
        new = command(name, text, example)
        new.add_argument("id", metavar="ID", type=_job if name == "stop" else _machine)
        why(new)
        who(new)

    new = command("end", "change when a job is expected to end", 'lhre end hil-430 --ends "Jan 4 18:00"',
                  "This does not stop it. The team sees the new end.")
    new.add_argument("id", type=_job, metavar="ID")
    ends(new)
    new.add_argument("--stop-at-end", action="store_true", help="stop it at --ends")
    why(new, "the reason. Needed for the job of another person, and for never")
    who(new)

    new = command("adopt", "file work that already runs", 'lhre adopt --pid 7660 -m "Tire sweep for #612"',
                  "For work that was started without lhre.")
    target = new.add_mutually_exclusive_group()
    target.add_argument("--pid", type=_threads, metavar="N", help="a process, with all its children")
    target.add_argument("--container", metavar="NAME", help="a Docker container")
    job(new, "why it runs, one line. Required. The team reads it")

    new = command("shell", "file the work that you do by hand", 'lhre shell --on hil -m "gdb on the EKF crash, #640" -c 8',
                  "All that you start in this shell is one job. It ends with the shell.")
    job(new, "why, one line. Required. The team reads it")

    for name, text, example in [
        ("close", "mark a machine as do-not-use: nobody starts anything", 'lhre close red-mesa --until never --why "broken fan"'),
        ("reserve", "keep a machine for one person: nobody else starts anything", 'lhre reserve hil --until 23:00 --why "showcase capture"'),
        ("open", "end a close, a reserve or a pause", 'lhre open hil --why "capture is done"'),
    ]:
        new = command(name, text, example)
        new.add_argument("machine", type=_machine, metavar="MACHINE")
        why(new)
        who(new)
        if name != "open":
            ends(new, "--until")
        if name == "reserve":
            new.add_argument("--exclusive", action="store_true",
                             help="nobody starts anything, for a thing that is not a job, such as a game server")

    new = command("leave", "take a machine out of the team's machines for good", 'lhre leave red-mesa --why "back to its owner"',
                  "Nothing new starts there. When the last job has ended, this removes lhre there, which needs sudo.\n"
                  "What the jobs wrote stays. After Ctrl-C the machine stays closed. Type it again to go on, or\nlhre open to take it back.")
    new.add_argument("machine", nargs="?", type=_machine, metavar="MACHINE", help="else the machine that you are on")
    why(new)
    who(new)
    new.add_argument("--now", action="store_true", help="stop the jobs that run. Else they go on until they end")

    new = command("me", "save your name on this computer, for the jobs that you file", 'lhre me "Ada Park"')
    new.add_argument("name", nargs="?", metavar="NAME")
    return top


def target(args):
    """The machine that the command names, or None."""
    job = JOB_ID.fullmatch(getattr(args, "id", None) or "")
    if args.command == "leave" and args.machine:
        return args.machine
    return job[1] if job else args.on


def on(argv, machine):
    """The same words with another machine for --on."""
    words, command = split(argv)
    words = [machine if before == "--on" else f"--on={machine}" if word.startswith("--on=") else word
             for before, word in zip(["", *words], words, strict=False)]
    return [*words, *(["--", *command] if command is not None else [])]


def split(argv):
    """The words for lhre, and the command after `--` (None: no `--`)."""
    if "--" not in argv:
        return argv, None
    at = argv.index("--")
    return argv[:at], argv[at + 1:]


def fixed(argv, *add):
    """The same command with more words."""
    words, command = split(argv)
    tail = ["--", *command] if command else []
    return f"lhre {shlex.join([*words, *add, *tail])}"


def parse(argv):
    """The arguments of a command, or Refused with the correct one."""
    if argv[:1] == ["help"]:
        argv = [*argv[1:], "--help"]
    words, command = split(argv)
    args, extra = _parser().parse_known_args(words or ["--help"])
    args.run = command
    if extra:
        raise _not_understood(argv, extra)
    _check(args, argv)
    return args


def _not_understood(argv, extra):
    words, command = split(argv)
    if extra[0].startswith("-"):
        ours = OTHER_TOOLS.get(extra[0])
        return Refused(f"There is no {extra[0]}. " + (f"Use {ours}." if ours else f"See: lhre {argv[0]} --help"))
    first = words.index(extra[0])
    if argv[0] == "run" and command is None:
        return Refused("Put -- before the command.", f"lhre {shlex.join([*words[:first], '--', *words[first:]])}")
    text = f'I do not understand "{" ".join(extra)}". A text with spaces needs quotes.'
    if not (words[first - 2].startswith("-") or argv[0] == "me"):
        return Refused(text)
    # Put the words of the text together again.
    last = first
    while last < len(words) and not words[last].startswith("-"):
        last += 1
    fix = fixed([*words[:first - 1], " ".join(words[first - 1:last]), *words[last:], *argv[len(words):]])
    if over_plain_ssh():
        return Refused(f"{text} ssh removed yours, so put the whole command in quotes too.", f'ssh MACHINE "{fix}"')
    return Refused(text, fix)


def over_plain_ssh():
    """True for `ssh hil lhre ...`, where ssh already removed one pair of quotes."""
    return "SSH_CONNECTION" in os.environ and "SSH_TTY" not in os.environ


def _check(args, argv):
    need = []  # (what is missing, the words to add)
    if args.command in ("run", "adopt", "shell"):
        if not (args.title or "").strip():
            need.append(("-m is missing. It says why, in one line, for the team.", ["-m", "WHY, #ISSUE"]))
        for flag in ("personal", "exclusive"):
            if getattr(args, flag) and not args.ends:
                need.append((f"--{flag} needs an end: {ENDS}.", ["--ends", "+3h"]))
                break
        if args.command == "adopt" and not (args.pid or args.container):
            need.append(("Say what to adopt: --pid N or --container NAME.", ["--pid", "N"]))
        if args.ends == "never" and not args.why:
            need.append(("--ends never needs a reason.", ["--why", "TEXT"]))
    if args.command == "run":
        if args.now and not args.why:
            need.append(("--now skips the line. Say why: the people who wait read it.", ["--why", "TEXT"]))
        if not args.run:
            raise Refused("The command is missing. It comes after --.", f"{fixed(split(argv)[0])} -- COMMAND")
        _check_script(args.run)
    if args.on == ANY:
        if args.command != "run":
            raise Refused("--on any works only with lhre run. `lhre free` shows all machines.")
        if args.after:
            raise Refused("A job can wait only for a job of its own machine.", fixed(on(argv, JOB_ID.fullmatch(args.after[0])[1])))
    if args.command in ("stop", "pause", "resume", "close", "open", "reserve", "leave") and not args.why:
        need.append((f"lhre {args.command} needs a reason. The team reads it.", ["--why", "TEXT"]))
    if args.command in ("close", "reserve") and not args.ends:
        need.append((f"Say until when: {ENDS}.", ["--until", "+3h"]))
    if args.command == "end" and not args.ends:
        raise Refused(f"lhre end changes when a job is expected to end: {ENDS}. To stop the job: "
                      f"lhre stop {args.id} --why TEXT", fixed(argv, "--ends", "+3h"))
    if need:
        words = [word for _, add in need for word in add]
        raise Refused(" ".join(text for text, _ in need), fixed(argv, *words))


def _check_script(command):
    """Refuse `bash -c echo a b`: bash runs only `echo`, and the quotes were lost on the way."""
    shell = os.path.basename(command[0]) in ("bash", "sh", "zsh", "dash")
    flag = next((n for n, word in enumerate(command[1:3], 1) if re.fullmatch(r"-\w*c", word)), None)
    if not shell or not flag:
        return
    script, rest = command[flag + 1:flag + 2], command[flag + 2:]
    if not script or (rest and not re.search(r"\$[\d@*#{]", script[0])):
        raise Refused(f"The quotes of your command were lost: {' '.join(command[:flag + 1])} would run only "
                      f"`{''.join(script)}`. Write the command to a file, and run that.",
                      'lhre run --on MACHINE -m "WHY" --send job.sh -- bash job.sh')
