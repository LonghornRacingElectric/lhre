"""Keeps the `merge-conflict` label on the PRs that conflict with their base.

`pr-conflicts.yml` runs this script. With $PR_NUMBER it looks at that PR,
otherwise at each open PR. Calls GitHub with `gh`, for the repo in $GH_REPO.
"""

import json
import os
import subprocess
import sys
import time

LABEL = "merge-conflict"
FIELDS = "number,state,mergeable,labels"
COMMENT = (
    "This PR conflicts with its base branch, so GitHub isn't running CI on it and "
    "`All checks passed` will never report. Merge or rebase the base branch in to get "
    "checks back; this label comes off on its own once the conflict is gone."
)
ATTEMPTS = 6
WAIT_S = 10


def gh(*args, missing_ok=False):
    """Runs `gh` and returns its output. `missing_ok` accepts an HTTP 404."""
    answer = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if answer.returncode and not (missing_ok and "HTTP 404" in answer.stderr):
        sys.exit(f"gh {' '.join(args[:4])} failed: {answer.stderr.strip()}")
    return answer.stdout


def read_prs(number, run):
    if number:
        return [json.loads(run("pr", "view", number, "--json", FIELDS))]
    return json.loads(run("pr", "list", "--state", "open", "--limit", "200", "--json", FIELDS))


def computing(pr):
    return pr["state"] == "OPEN" and pr["mergeable"] == "UNKNOWN"


def change(pr):
    """Returns "add", "remove" or None for the label of `pr`."""
    labeled = any(label["name"] == LABEL for label in pr["labels"])
    if labeled and (pr["state"] == "MERGED" or pr["mergeable"] == "MERGEABLE"):
        return "remove"
    if not labeled and pr["state"] == "OPEN" and pr["mergeable"] == "CONFLICTING":
        return "add"
    return None


def main(repo, number="", run=gh, sleep=time.sleep):
    # GitHub computes mergeability only when something asks, after each push
    # to the PR or its base. The first read starts that.
    prs = read_prs(number, run)
    for _ in range(ATTEMPTS - 1):
        if not any(map(computing, prs)):
            break
        sleep(WAIT_S)
        prs = read_prs(number, run)
    for pr in prs:
        issue = f"repos/{repo}/issues/{pr['number']}"
        action = change(pr)
        if action == "add":
            print(f"#{pr['number']} conflicts with its base")
            run("api", f"{issue}/labels", "-f", f"labels[]={LABEL}")
            run("api", f"{issue}/comments", "-f", f"body={COMMENT}")
        elif action == "remove":
            print(f"#{pr['number']} no longer conflicts")
            # Another run can take the label off first.
            run("api", "-X", "DELETE", f"{issue}/labels/{LABEL}", missing_ok=True)
        elif computing(pr):
            print(f"#{pr['number']}: GitHub has no answer yet, so its label stays as it is")


if __name__ == "__main__":
    main(os.environ["GH_REPO"], os.environ.get("PR_NUMBER", ""))
