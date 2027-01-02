"""The few calls to Slack that the bot needs."""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .beam import members


class SlackError(RuntimeError):
    """Slack refused a call. The text is Slack's own word for it."""


class Slack:
    def __init__(self, token, sleep=time.sleep):
        self.token, self.sleep = token, sleep

    def __call__(self, method, **args):
        for _ in range(3):
            request = urllib.request.Request(
                f"https://slack.com/api/{method}",
                data=urllib.parse.urlencode({k: v if isinstance(v, str) else json.dumps(v) for k, v in args.items()}).encode(),
                headers={"Authorization": f"Bearer {self.token}"})
            try:
                with urllib.request.urlopen(request, timeout=20) as reply:
                    answer = json.load(reply)
            except urllib.error.HTTPError as error:
                if error.code != 429:
                    raise
                self.sleep(int(error.headers.get("Retry-After", 30)))
                continue
            if not answer["ok"]:
                raise SlackError(f"{method}: {answer['error']}")
            return answer
        raise SlackError(f"{method}: too many calls")

    def _pages(self, method, **args):
        cursor = ""
        while True:
            page = self(method, limit=1000, cursor=cursor, **args)
            yield page
            cursor = page.get("response_metadata", {}).get("next_cursor", "")
            if not cursor:
                return

    def channel(self, name):
        """The id of a public channel. The bot joins it."""
        for page in self._pages("conversations.list", types="public_channel", exclude_archived=True):
            for channel in page["channels"]:
                if channel["name"] == name.lstrip("#"):
                    if not channel["is_member"]:
                        self("conversations.join", channel=channel["id"])
                    return channel["id"]
        raise SlackError(f"there is no public channel {name}")

    def members(self):
        """All people of the workspace, as {"id", "name", "email"}."""
        return [person for page in self._pages("users.list") for person in members(page)]
