"""What a request must say before it becomes a job. Each refusal says what to add.

`door.py` has checked the form of each field already.
"""

import re
import shlex

from lhre_machines import contract
from lhre_machines.jobs.door import FAR, Refused, plain
from lhre_machines.jobs.job_start import SESSION

ASK_AGAIN = 7 * 86400  # seconds until we ask again about a job without an end
ENDS = 'Add --ends "Jan 4 18:00", "~Jan 4", or --ends never --why TEXT.'
CHECKED = 20_000  # letters. We do not look for secrets in a longer command, so it counts as one


def declared_end(end, why, now):
    """The `end` of a record, from what a person declared. None: nobody said an end."""
    if not end:
        return dict(contract.UNKNOWN_END)
    if end["kind"] == "indefinite":
        if not why:
            raise Refused("A job without an end needs a reason.", "Add --why TEXT, or give an end.")
        return {"kind": "indefinite", "low": None, "high": int(now) + ASK_AGAIN, "basis": why}
    if end["kind"] not in ("declared", "approximate") or end["high"] is None:
        raise Refused("This is not an end.", ENDS)
    low = end["high"] if end["low"] is None else end["low"]
    until(end["high"], now)
    if not now - FAR <= low <= end["high"]:
        raise Refused("This end is over before it begins.", ENDS)
    return {"kind": end["kind"], "low": low, "high": end["high"], "basis": None}


def until(at, now):
    """Refuse an end that is over, or so far away that somebody typed a wrong number."""
    if at <= now:
        raise Refused("This end is over already.", ENDS)
    if at > now + FAR:
        raise Refused("This end is more than 2 years away.", "For something without an end, use never, and say why.")


def check(args, person, config, threads):
    """Raise Refused if this machine cannot take the job, or if the team would miss something."""
    name, caps, needs = config["name"], config.get("caps", {}), args["needs"] or {}
    if not config.get("takes_jobs"):
        raise Refused(f"{name} takes no jobs.", "`lhre free` shows the machines that do.")
    if not args["title"]:
        raise Refused("A job needs one line that says why it runs.", 'Add -m "WHY, #ISSUE".')
    if not person:
        raise Refused("Whose job is this? Your login does not say it.",
                      "Add --for NAME, or save your name once on your computer: lhre me NAME.")
    if caps.get("ask") and not args["production"]:
        raise Refused(f"{name} has live services, and a job can make them slow. A job gets at most {threads} threads.",
                      f"If you are sure, add {caps['ask']}.")
    if needs.get("exclusive") and not caps.get("allow_exclusive", True):
        raise Refused(f"{name} takes no exclusive jobs, because it has live services.")
    if needs.get("exclusive") and needs.get("spare"):
        raise Refused("A job cannot be exclusive and spare.", "Leave out --exclusive or --spare.")
    for flag, on in (("personal", args["personal"]), ("exclusive", needs.get("exclusive"))):
        if on and (args["end"] or {}).get("kind") not in ("declared", "approximate", "indefinite"):
            raise Refused(f"A job with --{flag} needs an end.", ENDS)


def not_for_a_disk(command, variables):
    """What looks like a secret in a command or in its variables, or None."""
    if sum(map(len, command)) > CHECKED:
        return "a part of this long command"
    if sum(len(name) + len(value) for name, value in variables.items()) > 5 * CHECKED:
        return "a part of these long variables"
    if contract.hide_secrets(command) != shlex.join(command):
        return "a word in the command"
    for name, value in variables.items():
        if not SESSION.fullmatch(name) and (
                contract.hide_secrets(f"{name}=x") != f"{name}=x" or "***" in contract.hide_secrets(value)):
            return plain(name, 80)
    return None


def shown(command):
    """The command for the record: one line, without secrets, and not longer than a person reads."""
    words, left = [], CHECKED
    for word in command:
        words.append(word if len(word) <= left else f"{word[:left]}...")
        left -= len(word) + 1
        if left <= 0:
            break
    return plain(contract.hide_secrets(words)), plain(contract.kind_of(words))


def refs(title, more):
    return list(dict.fromkeys(re.findall(r"#\d+", " ".join([title, *(more or [])]))))


def short(folder, home):
    """`~/agents` for a folder in the home of the person."""
    return f"~{folder[len(home):]}" if folder == home or folder.startswith(f"{home}/") else folder
