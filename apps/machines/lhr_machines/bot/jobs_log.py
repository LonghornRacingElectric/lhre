"""What the bot writes in #jobs-log: one message for each job, which it edits, and replies for events.

The message is quiet. A reply that the whole channel sees is only for something that a person
must know: a job that failed or was lost, work that somebody else stopped, or a job past its end.
"""

import datetime
import zoneinfo

AUSTIN = zoneinfo.ZoneInfo("America/Chicago")
COLORS = {"queued": "#64767f", "starting": "#00709e", "running": "#00709e", "paused": "#c98300",
          "finished": "#64767f", "failed": "#b3202c", "lost": "#b3202c", "stopped": "#64767f"}


def escape(text):
    """Text from a person or a job. Slack reads mentions and links only between < and >."""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def clock(at, now):
    """`12:17 PM`, with the day if it is not today."""
    time = datetime.datetime.fromtimestamp(at, AUSTIN)
    text = time.strftime("%I:%M %p").lstrip("0")
    if time.date() == datetime.datetime.fromtimestamp(now, AUSTIN).date():
        return text
    return f"{time.strftime('%b')} {time.day}, {text}"


def duration(seconds):
    minutes = round(seconds / 60)
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"


def end_text(end, now):
    """When a job ends, as a part of a sentence. Empty if nobody knows."""
    if end["kind"] == "indefinite":
        return "no end given"
    if end["low"] is None:
        return ""
    low, high = clock(end["low"], now), clock(end["high"], now)
    if end["kind"] == "approximate":
        return f"ends about {low}"
    return f"ends {low}" if low == high else f"ends {low} to {high}"


def units_text(units):
    if not units or not units["total"]:
        return ""
    failed = f", {units['failed']} failed" if units["failed"] else ""
    return f"{units['done']} of {units['total']} done{failed}"


def state_text(job, now):
    """One sentence on the state of a job."""
    state, machine = job["state"], job["machine"]
    parts = {
        "queued": [f"Queued on {machine}", job["reason"]],
        "starting": [f"Starting on {machine}"],
        "running": [f"Running on {machine} since {clock(job['started_at'] or now, now)}", end_text(job["end"], now)],
        "paused": [f"Paused on {machine}", job["reason"]],
    }.get(state)
    if parts is None:
        ran = f" after {duration(job['ended_at'] - job['started_at'])}" if job["started_at"] else ""
        parts = [f"{state.capitalize()}{ran} on {machine}", job["reason"]]
    text = escape(", ".join(p for p in parts if p)) + "."
    units = units_text(job["units"])
    return f"{text} {units}." if units else text


def message(job, now, site):
    """The message of a job, as the arguments of chat.postMessage."""
    who = escape(job["person"]) + (f" ({escape(job['agent'])} agent)" if job["agent"] else "")
    marks = [m for m, on in (("personal", job["personal"]), ("exclusive", job["needs"]["exclusive"])) if on]
    line = ", ".join([who, *marks, *map(escape, job["refs"])])
    title = f"*<{site}/j/{job['id']}|{job['id']}>* {escape(job['title'])}"
    return {
        "text": f"{job['id']} {escape(job['title'])}: {state_text(job, now)}",
        "attachments": [{"color": COLORS[job["state"]], "mrkdwn_in": ["text"],
                         "text": f"{title}\n{state_text(job, now)}\n{line}"}],
    }


def events(job, seen):
    """What happened since `seen`, as (text, loud). `seen` is what `remember` returned last."""
    found = []
    for action in job["actions"][seen["actions"]:]:
        loud = action["person"] != job["person"] and action["what"] in ("stop", "pause")
        past = {"stop": "Stopped", "pause": "Paused", "resume": "Resumed"}.get(action["what"], action["what"].capitalize())
        found.append((f"{past} by {escape(action['person'])}: {escape(action['reason'])}", loud))
    if job["state"] != seen["state"] and job["state"] in ("failed", "lost"):
        units = units_text(job["units"])
        found.append((f"{job['state'].capitalize()}: {escape(job['reason'] or 'no reason given')}"
                      + (f". {units}." if units else ""), True))
    elif job["state"] != seen["state"] and job["state"] == "finished" and (job["units"] or {}).get("failed"):
        found.append((f"Finished. {units_text(job['units'])}.", False))
    for note, text in (("past_end", "Past its end, and still running. Change it with `lhr end`."),
                       ("stalled", "No output and no CPU work for 15 minutes."),
                       ("disturbed", "Other work ran beside this exclusive job.")):
        if note in job["notes"] and note not in seen["notes"]:
            found.append((text, note == "past_end"))
    return found


def remember(job):
    return {"state": job["state"], "actions": len(job["actions"]), "notes": list(job["notes"])}


NOTHING = {"state": None, "actions": 0, "notes": []}


def sync(jobs, memory, now, site, slack, channel, people):
    """Bring the channel up to date with `jobs`. `memory` maps a job to its message, and changes.

    `people` maps a person to a Slack user id. Returns the number of calls to Slack.
    """
    calls = 0
    for job in sorted(jobs, key=lambda j: j["filed_at"]):
        known = memory.get(job["id"])
        if known is None and job["filed_at"] < memory["since"]:
            continue  # Older than the bot.
        body = message(job, now, site)
        if known is None:
            ts = slack("chat.postMessage", channel=channel, unfurl_links=False, **body)["ts"]
            known = memory[job["id"]] = {"ts": ts, "text": body["text"], "at": now, **NOTHING}
            calls += 1
        elif body["text"] != known["text"] and (job["state"] != known["state"] or now - known["at"] >= 60):
            # Progress changes often. One edit a minute is enough, but a new state shows at once.
            slack("chat.update", channel=channel, ts=known["ts"], **body)
            known.update(text=body["text"], at=now)
            calls += 1
        for text, loud in events(job, known):
            ping = f"<@{people[job['person']]}> " if loud and job["person"] in people else ""
            slack("chat.postMessage", channel=channel, thread_ts=known["ts"], reply_broadcast=loud,
                  unfurl_links=False, text=f"{ping}{job['id']}: {text}")
            calls += 1
        known.update(remember(job))
    active = {job["id"] for job in jobs}
    for old in [k for k in memory if k != "since" and k not in active and now - memory[k]["at"] > 7 * 86400]:
        del memory[old]
    return calls
