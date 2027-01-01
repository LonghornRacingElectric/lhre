"""When a job ends: from earlier jobs of the same kind, and from how many of its units are done."""

from statistics import median


def earlier(records):
    """What an estimate needs from finished jobs of the same kind, newest first."""
    return [{"id": job["id"], "seconds": job["ended_at"] - job["started_at"],
             "total": (job["units"] or {}).get("total"), "parallel": (job["units"] or {}).get("parallel")}
            for job in records if _is_normal(job)]


def _is_normal(job):
    """False for a job that took longer than it needs, or that has an unknown start."""
    return not ({"stalled", "disturbed", "adopted"} & set(job["notes"])
                or any(action["what"] == "pause" for action in job["actions"]))


def _from_earlier(history, units):
    """(seconds, words), or None when the history says too little."""
    if units and units["total"]:
        same = [job for job in history if job["total"] and job["parallel"] == units["parallel"]]
        seconds = [job["seconds"] / job["total"] * units["total"] for job in same]
    else:
        # Without a count, two jobs can differ by anything.
        same = history if len(history) >= 3 else []
        seconds = [job["seconds"] for job in same]
    if not same:
        return None
    return median(seconds), same[0]["id"] if len(same) == 1 else f"{len(same)} earlier runs of this kind"


def duration(history, units, elapsed):
    """(shortest, longest, words) for the whole job in seconds, or None when nobody can know."""
    past = _from_earlier(history, units)
    done, total = (units["done"], units["total"]) if units and units["total"] else (0, 0)
    if done:
        half = (units["parallel"] or 1) / 2
        by_count = elapsed * (total + half) / (done + half)
        weight = min(1, 2 * done / total) if past else 1
        count = f"{done} of {total} runs"
        seconds = weight * by_count + (1 - weight) * (past[0] if past else 0)
        words = f"{past[1]} and {count}" if weight < 1 else count
    elif past:
        seconds, words = past
    else:
        return None
    error = 0.15 if total and done >= 0.75 * total else 0.4
    return seconds * (1 - error), seconds * (1 + error), words
