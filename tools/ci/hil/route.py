"""Decides whether the Autonomy (colcon) job runs on hil, for ci.yml's Changes job.

Appends one `autonomy_hil=true|false` line to $GITHUB_OUTPUT and logs why.
The job goes to hil only when nothing argues against it:
a fork PR, the AUTONOMY_RUNNER variable set to anything but `hil`, no token,
a failed or odd API answer, or no online runner with the `hil` label all mean
GitHub's runner, which always works. A job sent to an offline hil would
queue for a day instead.

Reading runner status takes Administration: read, which GITHUB_TOKEN can't
have, so the job mints a GitHub App token for it (README.md, "Automatic
fallback"). Standard library only: Changes runs this with the runner's python3.
"""

import json
import os
import sys
import urllib.request

LABEL = "hil"
API = "https://api.github.com"
TIMEOUT_S = 10


def route(*, override, event, head_repo, repo, runners):
    """(on_hil, reason). `runners` returns the runners API's JSON, or is None without a token."""
    # A fork's workflow file is the fork's own, so its code never reaches hil,
    # whatever the variable says. Only a pull_request run can be a fork's. A
    # merge queue run (merge_group) has no head repo: it comes from a branch
    # of this repo after its PR got an approval, a fork PR's too.
    if event == "pull_request" and head_repo != repo:
        return False, "fork PR"
    if override == "hil":
        return True, "AUTONOMY_RUNNER is hil"
    if override:
        return False, f"AUTONOMY_RUNNER is {override!r}"
    if runners is None:
        return False, "no token to read hil's runner status (README.md, Automatic fallback)"
    try:
        answer = runners()
        online = [
            r["name"]
            for r in answer["runners"]
            if r["status"] == "online" and LABEL in {label["name"] for label in r["labels"]}
        ]
    except Exception as error:  # noqa: BLE001 - any failure falls back to GitHub
        return False, f"runner check failed: {type(error).__name__}: {error}"
    if not online:
        return False, f"no online runner labeled {LABEL}"
    return True, f"runner {', '.join(online)} is online"


def fetch_runners(repo, token):
    """The repo's self-hosted runners (at most 100, far more than it has)."""
    request = urllib.request.Request(
        f"{API}/repos/{repo}/actions/runners?per_page=100",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        return json.load(response)


def main(env=os.environ, fetch=fetch_runners):
    """Append the decision to $GITHUB_OUTPUT (stdout without one); log why on stdout."""
    repo = env.get("REPO", "")
    token = env.get("RUNNER_TOKEN", "")
    try:
        on_hil, reason = route(
            override=env.get("OVERRIDE", ""),
            event=env.get("EVENT", ""),
            head_repo=env.get("HEAD_REPO", ""),
            repo=repo,
            runners=(lambda: fetch(repo, token)) if token else None,
        )
    except Exception as error:  # noqa: BLE001 - routing must never fail Changes
        on_hil, reason = False, f"routing failed: {error}"
    print(f"Autonomy (colcon) runs on {'hil' if on_hil else 'GitHub'}: {reason}")
    if not on_hil and reason != "fork PR":
        # Shows on the run's summary page, so a fallback isn't silent.
        print(f"::notice title=Autonomy runner::On GitHub's runner: {reason}")
    line = f"autonomy_hil={'true' if on_hil else 'false'}\n"
    if env.get("GITHUB_OUTPUT"):
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(line)
    else:
        sys.stdout.write(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
