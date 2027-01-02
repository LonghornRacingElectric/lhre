"""Who has the Beam machine: between its Slack channel and the marks of the server.

People write `@name on` when they start, and answer `off` in the thread of that message. Who comes back
answers `on again` there. Most write from the account that the computer has, and not from their own. A claim can
also come from the card on the computer or from the site. The bot repeats those in the same way, so the
channel stays the one place that says who has the computer.
"""

import re

from .jobs_log import escape

MENTION = re.compile(r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>")
QUIET = 3 * 3600
IDLE = 3600
# A whole message without a name. `on christmas eve is crazy` is talk.
ON, OFF = ("on", "on again", "back on"), ("done", "out")


def _words(text):
    return [word for w in MENTION.sub(" ", text).lower().split() if (word := w.strip(".,!"))]


def _claimed_by(message, shared, claim=None):
    """The ids of the people who claim the computer with this message, or None for a question or a story.

    `shared` is the account of the computer itself. Without a name in the message, it speaks for the people of
    `claim`, if the message is an answer to that.
    """
    users, words = MENTION.findall(message["text"]), _words(message["text"])
    if users:
        return users if not words or words[0] == "on" else None
    if " ".join(words) not in ON:
        return None
    if message.get("user") not in (None, shared):
        return [message["user"]]
    return _claimed_by(claim, shared) if claim and message.get("thread_ts") == claim["ts"] != message["ts"] else None


def claim_of(messages, shared=None):
    """The newest message that claims the computer, also one of our own, or None. Its thread has the `off`."""
    return next((message for message in messages if _claimed_by(message, shared)), None)


def last_word(messages, shared=None, claim=None):
    """The newest `on` or `off` as {"users": [...], "at": time}, or None. An `off` has no users.

    `messages` has the newest first, with the answers to `claim`.
    """
    for message in messages:
        if message.get("bot_id"):
            continue  # Our own message repeats a mark that the server has already.
        words, answers = _words(message["text"]), claim and message.get("thread_ts") == claim["ts"]
        if words[:1] == ["off"] or (answers and " ".join(words) in OFF):
            return {"users": [], "at": float(message["ts"])}
        if users := _claimed_by(message, shared, claim):
            return {"users": users, "at": float(message["ts"])}
    return None


def left(claimed_at, now, quiet_since, idle_for):
    """True when nobody has used the machine for hours.

    The program on the computer asks much earlier. This is for when that program does not run.
    `quiet_since` is when the other load went under 2 threads, or None while it is busy.
    `idle_for` is the time in seconds since the last key or mouse input, or None if unknown.
    """
    if quiet_since is None:
        return False
    quiet = now - max(quiet_since, claimed_at)
    if idle_for is None:
        return quiet >= QUIET
    return quiet >= IDLE and idle_for >= IDLE


def marks(machine, word, person, quiet_since, now, posts=True):
    """The marks to send, from the last word in the channel and what the server knows.

    Without `posts`, the channel does not hear when a claim times out. So then it does not time out.
    """
    current = machine["mark"]
    new = {"schema": 1, "machine": machine["name"], "job": None, "until_at": None}
    opened = {**new, "state": "open", "person": None, "reason": None, "until_kind": None}
    if current["state"] not in ("open", "reserved") and not current["job"]:
        return []  # A claim does not open a machine that a person closed. An exclusive job gives way.
    if word and word["at"] > (current["from_at"] or 0):
        if word["users"]:
            return [{**new, "state": "reserved", "person": person, "reason": None, "from_at": word["at"],
                     "until_kind": "unknown", "via": "slack"}]
        return [{**opened, "from_at": word["at"], "via": "slack"}] if current["state"] == "reserved" else []
    if posts and current["state"] == "reserved" and current.get("via") == "slack":
        if left(current["from_at"], now, quiet_since, (machine["sample"] or {}).get("idle_for")):
            return [{**opened, "from_at": now, "via": "timeout"}]
    return []


def post(mark, last, mention):
    """The text for the channel when the mark changed somewhere else, or None.

    `last` is the mark that the channel knows. `mention` makes a Slack mention from a name.
    """
    if last is None or last["from_at"] == mark["from_at"]:
        return None
    via, held = mark.get("via"), last["state"] == "reserved" and last["person"]
    if mark["state"] == "reserved" and mark["person"] and via in ("computer", "site"):
        return f"{mention(mark['person'])} on"
    if mark["state"] == "open" and held and via in ("computer", "site"):
        return "off"
    if mark["state"] == "open" and held and via == "timeout":
        return "off (timed out)"
    return None


def members(answer):
    """The people in one page of `users.list`, for the card on the computer and for the site."""
    return [{"id": user["id"], "name": user["profile"].get("real_name") or user["name"],
             "email": user["profile"].get("email")}
            for user in answer["members"] if not user["deleted"] and not user["is_bot"] and user["id"] != "USLACKBOT"]


def mentions(people):
    """A function from a name to a mention. A name that two members have stays text, and calls nobody."""
    ids = {}
    for person in people:
        ids.setdefault(person["name"], []).append(person["id"])
    return lambda name: f"<@{ids[name][0]}>" if len(ids.get(name, [])) == 1 else escape(name)
