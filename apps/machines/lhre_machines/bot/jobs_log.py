"""What the bot writes in #jobs-log: one message for each job, which it edits, and replies for events.

The form is the one of GitHub's messages in #software-review: what happened and by whom, a linked title,
pairs of a name and a value, and the source with its time. Values and no sentences. A reply that the whole
channel sees is only for something that a person must know: a job that failed or was lost, work that
somebody else stopped, or a job past its end.
"""

import datetime
import re
import sys
import zoneinfo

from ..contract import size

AUSTIN = zoneinfo.ZoneInfo("America/Chicago")
# The colors of GitHub: grey waits, yellow runs, green is good, red failed, orange needs a look.
GREY, YELLOW, GREEN, RED, ORANGE = "#6a737d", "#dbab09", "#28a745", "#cb2431", "#d15704"
STATES = {"queued": ("Queued", GREY), "starting": ("In progress", YELLOW), "running": ("In progress", YELLOW), "paused": ("Paused", GREY),
          "finished": ("Completed", GREEN), "failed": ("Failed", RED), "lost": ("Lost", RED), "stopped": ("Cancelled", GREY)}
REPO = "https://github.com/LonghornRacingElectric/lhre"
ICON = "https://avatars.githubusercontent.com/u/14796782?s=32"  # the picture of our GitHub organization
JOB = re.compile(r"\b[a-z][a-z0-9-]*-\d+\b")


# Slack takes about one message a second in a channel. Jobs over this wait for the next round.
NEW_IN_A_ROUND = 8


def escape(text):
    """Text from a person or a job. Slack reads mentions and links only between < and >."""
    text = str(text)
    text = text if len(text) <= 300 else f"{text[:300]}..."
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def clock(at, now):
    """`12:17 PM`, with the day if it is not today."""
    try:
        time = datetime.datetime.fromtimestamp(at, AUSTIN)
    except (ValueError, OverflowError, OSError, TypeError):
        return "an unknown time"
    text = time.strftime("%I:%M %p").lstrip("0")
    if time.date() == datetime.datetime.fromtimestamp(now, AUSTIN).date():
        return text
    return f"{time.strftime('%b')} {time.day}, {text}"


def duration(seconds):
    """`21s`, `49m 3s`, `1h 35m`, `2d 4h`, as GitHub writes them"""
    seconds = max(0, round(seconds))
    for large, name, small, rest in ((86400, "d", 3600, "h"), (3600, "h", 60, "m"), (60, "m", 1, "s")):
        if seconds >= large:
            left = seconds % large // small
            return f"{seconds // large}{name}" + (f" {left}{rest}" if left else "")
    return f"{seconds}s"


def eta(end, now):
    """When a job ends. None if nobody knows."""
    if end["kind"] == "indefinite":
        return "none"
    if end["low"] is None:
        return None
    low, high = clock(end["low"], now), clock(end["high"], now)
    if end["kind"] == "approximate":
        return f"~{low}"
    return low if low == high else f"{low} - {high}"


def runs(units):
    """`8/20, 1 failed`"""
    if not units or not units["total"]:
        return None
    return f"{units['done']}/{units['total']}" + (f", {units['failed']} failed" if units["failed"] else "")


def resources(needs):
    marks = [name for name, on in (("GPU", needs["gpu"]), ("exclusive", needs["exclusive"]), ("spare", needs["spare"])) if on]
    return ", ".join([f"{needs['threads']} CPU", *([size(needs["memory"])] if needs["memory"] else []), *marks])


def waits_on(reason, site):
    """What a queued job waits for: the other jobs, or the state of the machine."""
    if re.match(r"somebody |\S+ asks if ", reason):
        return "machine in use"
    text = escape(reason)
    if jobs := JOB.findall(text):
        return ", ".join(f"<{site}/j/{job}|{job}>" for job in dict.fromkeys(jobs))
    return text


def error(job):
    """Why a job ended, as fields."""
    reason = job["reason"] or ""
    if found := re.fullmatch(r"(?:step (.+) exited|exit) (\d+)", reason):
        return [("Step", f"`{escape(found[1])}`")] * bool(found[1]) + [("Exit code", f"`{found[2]}`")]
    if found := re.match(r"killed by (\w+)", reason):
        return [("Signal", f"`{found[1]}`")]
    if reason.startswith("memory ran out"):
        return [("Error", "Out of memory")]
    if re.fullmatch(r"\S+ restarted", reason):
        return [("Error", "Machine rebooted")]
    return [("Error", escape(reason))] if reason else []


def sources(job):
    """The commit and the pull requests, as links."""
    found = []
    if commit := job["commit"]:
        found.append(("Commit", f"<{REPO}/commit/{escape(commit)}|`{escape(commit)[:8]}`>"))
    if job["refs"]:
        found.append(("Refs", ", ".join(f"<{REPO}/issues/{ref[1:]}|{ref}>" if re.fullmatch(r"#\d+", ref) else escape(ref) for ref in job["refs"])))
    return found


def fields(job, now, site):
    state, units = job["state"], runs(job["units"])
    found = [("Status", STATES[state][0])]
    if state == "queued":
        found += [("Waiting on", waits_on(job["reason"], site))] if job["reason"] else []
    elif job["ended_at"]:
        found += [("Duration", duration(job["ended_at"] - job["started_at"]))] if job["started_at"] else []
        found += error(job) if state in ("failed", "lost") else []
    elif when := eta(job["end"], now):
        found.append(("ETA", when))
    if state == "paused" and job["reason"]:
        found.append(("Reason", escape(job["reason"])))
    found += [("Runs", units)] if units else []
    found += [("Resources", resources(job["needs"]))] if not job["ended_at"] else []
    return found + sources(job)


def card(job, color, pairs, site):
    """The part with the colored line: a linked title, the fields, and the machine with the time."""
    return {
        "color": color, "fallback": f"{job['id']} {escape(job['title'])}", "title": f"{job['id']} {escape(job['title'])}", "title_link": f"{site}/j/{job['id']}",
        "fields": [{"title": name, "value": value, "short": True} for name, value in pairs], "mrkdwn_in": ["fields"],
        "footer": f"<{site}/m/{job['machine']}|{job['machine']}>", "footer_icon": ICON, "ts": int(job["started_at"] or job["filed_at"]),
    }


def message(job, now, site):
    """The message of a job, as the arguments of chat.postMessage."""
    agent = f" ({escape(job['agent'])})" if job["agent"] else ""
    color = ORANGE if job["state"] == "finished" and (job["units"] or {}).get("failed") else STATES[job["state"]][1]
    kind = "Personal job" if job["personal"] else "Job"
    return {"text": f"{kind} on {job['machine']} by {escape(job['person'])}{agent}", "attachments": [card(job, color, fields(job, now, site), site)]}


def events(job, seen, now, site, owner):
    """What happened since `seen`, as (message, loud). `seen` is what `remember` returned last. `owner` calls the person."""
    found, where = [], f"on {job['machine']}"
    ran = [("Duration", duration(job["ended_at"] - job["started_at"]))] if job["ended_at"] and job["started_at"] else []
    for action in job["actions"][seen["actions"]:]:
        loud = action["person"] != job["person"] and action["what"] in ("stop", "pause")
        past = {"stop": "cancelled", "pause": "paused", "resume": "resumed"}.get(action["what"], action["what"])
        text = f"Job {past} {where} by {escape(action['person'])}"
        if loud:
            found.append(({"text": f"{text}, cc {owner}", "attachments": [card(job, GREY, [("Reason", escape(action["reason"])), *ran], site)]}, True))
        else:
            found.append(({"text": f"{text}: {escape(action['reason'])}"}, False))
    if job["state"] != seen["state"] and job["state"] in ("failed", "lost"):
        units = runs(job["units"])
        pairs = [*error(job), *([("Runs", units)] if units else []), *ran, *sources(job)]
        found.append(({"text": f"Job {job['state']} {where} by {owner}", "attachments": [card(job, RED, pairs, site)]}, True))
    for note in job["notes"]:
        if note in seen["notes"]:
            continue
        if note == "past_end":
            pairs = [("Expected end", clock(job["end"]["high"], now)), ("Elapsed", duration(now - (job["started_at"] or now)))]
            found.append(({"text": f"Job overdue {where} by {owner}", "attachments": [card(job, ORANGE, pairs, site)]}, True))
        elif note == "stalled":
            found.append(({"text": f"Job stalled {where}: no output or CPU activity for 15m"}, False))
        elif note == "disturbed":
            found.append(({"text": f"Exclusive job {where} ran next to other load"}, False))
    return found


def remember(job):
    return {"state": job["state"], "actions": len(job["actions"]), "notes": list(job["notes"])}


NOTHING = {"state": None, "actions": 0, "notes": []}


def sync(jobs, memory, now, site, slack, channel, people):
    """Bring the channel up to date with `jobs`. `memory["jobs"]` maps a job to its message, and changes.

    `people` maps a person to a Slack user id. Returns the number of calls to Slack.
    """
    calls = new = 0
    posted = memory.setdefault("jobs", {})
    for job in sorted(jobs, key=lambda j: j["filed_at"]):
        known = posted.get(job["id"])
        if known is None and (job["filed_at"] < memory["since"] or new == NEW_IN_A_ROUND):
            continue  # Older than the bot, or too many at once.
        try:
            owner = f"<@{people[job['person']]}>" if job["person"] in people else escape(job["person"])
            body, found = message(job, now, site), events(job, known or NOTHING, now, site, owner)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
            # A strange record must not hide the other jobs.
            print(f"cannot show {job['id']}: {error!r}", file=sys.stderr, flush=True)
            continue
        if known is None:
            new += 1
            ts = slack("chat.postMessage", channel=channel, unfurl_links=False, **body)["ts"]
            known = posted[job["id"]] = {"ts": ts, "body": body, "at": now, **NOTHING}
            calls += 1
        elif body != known["body"] and (job["state"] != known["state"] or now - known["at"] >= 60):
            # Progress changes often. One edit a minute is enough, but a new state shows at once.
            slack("chat.update", channel=channel, ts=known["ts"], **body)
            known.update(body=body, at=now)
            calls += 1
        for reply, loud in found:
            slack("chat.postMessage", channel=channel, thread_ts=known["ts"], reply_broadcast=loud, unfurl_links=False, **reply)
            calls += 1
        known.update(remember(job))
    active = {job["id"] for job in jobs}
    for old in [k for k in posted if k not in active and now - posted[k]["at"] > 7 * 86400]:
        del posted[old]
    return calls
