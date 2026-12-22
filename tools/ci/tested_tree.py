"""Finds a passed PR run that tested the exact tree of a merge queue run.

The `Changes` job of a PR run uploads an artifact named
`tested-tree-<tree>`, where `<tree>` is the tree of the commit that the run
tests (the PR merged into its base). In a queue run, this script looks for
that artifact with the tree of the merge group commit. Identical trees have
identical files, `ci.yml` included. So if a PR run with that tree passed, a
second run of the same jobs on the same files only repeats it, and the
queue run can skip every area.

Appends `already_tested=true|false` and, when true, `tested_run=<url>` to
the file that $GITHUB_OUTPUT names, and prints a notice for the run's log.
Any doubt writes false, and the queue run checks its areas as usual.
"""

import json
import os
import re
import subprocess
import sys

ARTIFACT_PREFIX = "tested-tree-"
WORKFLOW = ".github/workflows/ci.yml"
# Dependabot's PR runs get no secrets, so they skip the telemetry
# integration tests. A queue run has the secrets and must run them.
NO_SECRETS_ACTORS = {"dependabot[bot]"}


def run_is_proof(run, repo_id):
    """True if `run` is a passed ci.yml PR run that had the repo's secrets."""
    return (
        run.get("event") == "pull_request"
        and run.get("path") == WORKFLOW
        and run.get("status") == "completed"
        and run.get("conclusion") == "success"
        # A fork's PR run gets no secrets, like Dependabot's.
        and (run.get("head_repository") or {}).get("id") == repo_id
        and (run.get("actor") or {}).get("login") not in NO_SECRETS_ACTORS
    )


def passed_run(tree, repo, repo_id, api):
    """Returns a passed PR run of ci.yml that tested `tree`, or None.

    `api` takes a REST path and returns the decoded JSON answer.
    """
    if not re.fullmatch(r"[0-9a-f]{40}", tree or ""):
        return None
    name = ARTIFACT_PREFIX + tree
    answer = api(f"repos/{repo}/actions/artifacts?name={name}&per_page=100")
    for artifact in answer.get("artifacts", []):
        workflow_run = artifact.get("workflow_run") or {}
        if artifact.get("name") != name or not workflow_run.get("id"):
            continue
        run = api(f"repos/{repo}/actions/runs/{workflow_run['id']}")
        if run_is_proof(run, repo_id):
            return run
    return None


def gh_api(path):
    out = subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def main(environ=os.environ, api=gh_api, log=sys.stdout):
    try:
        run = passed_run(
            environ.get("TREE", ""),
            environ["GITHUB_REPOSITORY"],
            int(environ["REPO_ID"]),
            api,
        )
    except (KeyError, ValueError, OSError, subprocess.CalledProcessError) as err:
        print(f"::warning::Could not look for a PR run of this tree ({err}), so every touched area runs.", file=log)
        run = None
    if run is None:
        lines = ["already_tested=false"]
        print("No passed PR run has this exact tree, so every touched area runs.", file=log)
    else:
        url = run.get("html_url", "")
        lines = ["already_tested=true", f"tested_run={url}"]
        print(f"::notice::PR run {url} passed on this exact tree, so this queue run skips every area.", file=log)
    with open(environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write("".join(line + "\n" for line in lines))


if __name__ == "__main__":
    main()
