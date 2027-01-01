"""What a request must say before it becomes a job. Each refusal says what to add."""

import re
import shlex

from lhr_machines import contract
from lhr_machines.jobs.job_start import SESSION

ASK_AGAIN = 7 * 86400  # seconds until we ask again about a job without an end
ENDS = 'Add --ends "Jan 4 18:00", "~Jan 4", or --ends never --why TEXT.'


class Refused(contract.Invalid):
    """A request that we do not do. Both texts go to the person."""

    def __init__(self, error, hint=None):
        super().__init__(error)
        self.hint = hint


def declared_end(end, why, now):
    """The `end` of a record, from what a person declared. None: nobody said an end."""
    if not end:
        return dict(contract.UNKNOWN_END)
    if end.get("kind") == "indefinite":
        if not why:
            raise Refused("A job without an end needs a reason.", "Add --why TEXT, or give an end.")
        return {"kind": "indefinite", "low": None, "high": int(now) + ASK_AGAIN, "basis": why}
    if end.get("kind") not in ("declared", "approximate") or not end.get("high"):
        raise Refused("This is not an end.", ENDS)
    if end["high"] <= now:
        raise Refused("This end is over already.", ENDS)
    return {"kind": end["kind"], "low": end.get("low") or end["high"], "high": end["high"], "basis": None}


def check(args, title, person, needs, config, threads):
    """Raise Refused if this machine cannot take the job, or if the team would miss something."""
    name, caps = config["name"], config.get("caps", {})
    ask = caps.get("ask")
    if not config.get("takes_jobs"):
        raise Refused(f"{name} takes no jobs.", "`lhr free` shows the machines that do.")
    if not title:
        raise Refused("A job needs one line that says why it runs.", 'Add -m "WHY, #ISSUE".')
    if not person:
        raise Refused("Whose job is this? Your login does not say it.",
                      "Add --for NAME, or save your name once on your computer: lhr me NAME.")
    if ask and not args.get(ask.lstrip("-").replace("-", "_")):
        raise Refused(f"{name} has live services, and a job can make them slow. A job gets at most {threads} threads.",
                      f"If you are sure, add {ask}.")
    if needs["exclusive"] and not caps.get("allow_exclusive", True):
        raise Refused(f"{name} takes no exclusive jobs, because it has live services.")
    if needs["exclusive"] and needs["spare"]:
        raise Refused("A job cannot be exclusive and spare.", "Leave out --exclusive or --spare.")
    for field, flag in (("threads", "-c"), ("memory", "--mem")):
        if needs[field] is not None and not (isinstance(needs[field], int) and needs[field] > 0):
            raise Refused(f"{needs[field]!r} is not a number for {flag}.")
    for flag, on in (("personal", args.get("personal")), ("exclusive", needs["exclusive"])):
        if on and (args.get("end") or {}).get("kind") not in ("declared", "approximate", "indefinite"):
            raise Refused(f"A job with --{flag} needs an end.", ENDS)


def plain(text):
    """One line without signs that a screen, SQLite or systemd cannot take."""
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", str(text)).encode(errors="replace").decode().split())


def secret_in(command, variables):
    """What looks like a secret in a command or in its variables, or None."""
    if contract.hide_secrets(command) != shlex.join(command):
        return "a word in the command"
    for name, value in variables.items():
        if not SESSION.fullmatch(name) and (
                contract.hide_secrets(f"{name}=x") != f"{name}=x" or "***" in contract.hide_secrets(value)):
            return name
    return None


def refs(title, more):
    return list(dict.fromkeys(re.findall(r"#\d+", " ".join([title, *(more or [])]))))


def short(folder, home):
    """`~/agents` for a folder in the home of the person."""
    return f"~{folder[len(home):]}" if folder == home or folder.startswith(f"{home}/") else folder
