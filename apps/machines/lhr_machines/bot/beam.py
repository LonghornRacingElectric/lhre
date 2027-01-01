"""Who has the Beam machine, from the messages in its Slack channel.

People write `@name on` when they start. Almost nobody writes `off`. So a claim ends with `off`,
with the next claim, or when the machine was quiet for long enough.
"""

import re

MENTION = re.compile(r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>")
QUIET = 3 * 3600
IDLE = 3600


def claim(messages):
    """The newest claim as {"users": [...], "at": time}, or None. `messages` has the newest first."""
    for message in messages:
        text = message["text"].strip()
        users = MENTION.findall(text)
        words = [w.strip(".,!") for w in MENTION.sub(" ", text).lower().split()]
        if words[:1] == ["off"]:
            return None
        # `@name on`, `ON @name` and only `@name` are claims. A question or a story is not.
        if users and (not words or words[0] == "on"):
            return {"users": users, "at": float(message["ts"])}
    return None


def still_held(claimed_at, now, quiet_since, idle_for):
    """False when the machine looks left.

    `quiet_since` is when its other load went under 2 threads, or None while it is busy.
    `idle_for` is the time in seconds since the last key or mouse input, or None if unknown.
    """
    if quiet_since is None:
        return True
    quiet = now - max(quiet_since, claimed_at)
    if idle_for is None:
        return quiet < QUIET
    return quiet < IDLE or idle_for < IDLE


REASON = "claimed in Slack"


def marks(machine, held, person, now):
    """The marks to send, from the claim `held` and what the server knows about `machine`.

    A mark that a person set after the claim stays. The bot opens only what it reserved itself.
    """
    current = machine["mark"]
    new = {"schema": 1, "kind": "mark", "machine": machine["name"], "job": None, "until_at": None}
    if held:
        if (current["from_at"] or 0) >= held["at"]:
            return []
        return [{**new, "state": "reserved", "person": person, "reason": REASON,
                 "from_at": held["at"], "until_kind": "unknown"}]
    if current["state"] == "reserved" and current["reason"] == REASON:
        return [{**new, "state": "open", "person": None, "reason": None, "from_at": now, "until_kind": None}]
    return []
