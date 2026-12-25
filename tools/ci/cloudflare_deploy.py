"""Records a Cloudflare build as a GitHub deployment.

Cloudflare reports each build to GitHub only as a check, and the GitHub app
in Slack does not post checks. It posts deployments. `cloudflare-deploys.yml`
runs this script when a check ends. If the check is a finished build of a
site on main, the script creates a deployment on the commit that Cloudflare
built, with the result of the build.

Reads the event from the file that $GITHUB_EVENT_PATH names, and calls the
REST API with `gh`.
"""

import json
import os
import subprocess
import sys

CLOUDFLARE_APP = "cloudflare-workers-and-pages"
QUEUE_BRANCH = "gh-readonly-queue/main/"
# The name of Cloudflare's check, then the environment and its address.
SITES = {
    "Workers Builds: lhr-autonomous": ("autonomous-website", "https://autonomous.lhre.org"),
}
# A cancelled or skipped build changes nothing on the site.
STATES = {"success": "success", "failure": "failure"}


def deployment(event):
    """Returns (deployment, status) to create for `event`, or None."""
    check = event.get("check_run") or {}
    site = SITES.get(check.get("name"))
    state = STATES.get(check.get("conclusion"))
    if (check.get("app") or {}).get("slug") != CLOUDFLARE_APP or not site or not state:
        return None
    # A commit from the merge queue keeps the name of its queue branch in the
    # check, also after it is on main.
    branch = (check.get("check_suite") or {}).get("head_branch") or ""
    if branch != "main" and not branch.startswith(QUEUE_BRANCH):
        return None
    environment, address = site
    return (
        {
            # The commit that Cloudflare built. main can be newer by now.
            "ref": check["head_sha"],
            "environment": environment,
            "description": f"Cloudflare publishes {address}",
            "auto_merge": False,
            # Other checks of the commit do not matter. The site is published.
            "required_contexts": [],
        },
        {
            "state": state,
            "environment_url": address,
            "log_url": check.get("details_url") or "",
        },
    )


def post(path, body):
    """Sends `body` to a REST path and returns the decoded JSON answer."""
    answer = subprocess.run(
        ["gh", "api", "--method", "POST", path, "--input", "-"],
        input=json.dumps(body),
        capture_output=True,
        text=True,
        check=False,
    )
    if answer.returncode:
        sys.exit(f"POST {path} failed: {answer.stderr.strip()} {answer.stdout.strip()}")
    return json.loads(answer.stdout)


def main(event, repo, api=post):
    found = deployment(event)
    if not found:
        print("Not a finished Cloudflare build of a site on main. Nothing to record.")
        return
    body, status = found
    created = api(f"repos/{repo}/deployments", body)
    api(f"repos/{repo}/deployments/{created['id']}/statuses", status)
    print(f"Recorded {body['environment']} at {body['ref']}: {status['state']}")


if __name__ == "__main__":
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
        main(json.load(f), os.environ["GITHUB_REPOSITORY"])
