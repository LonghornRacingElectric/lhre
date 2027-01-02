"""Check that the logsync worker is closed to other hosts and origins by default.

The worker has no sign-in. Compose sets LOGSYNC_HOST, so these defaults apply
when someone runs the image or the module without Compose.
"""

import os
import re
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).parent

with mock.patch.dict(os.environ):
    os.environ.pop("LOGSYNC_HOST", None)
    from app.config import Config


class DefaultsTest(unittest.TestCase):
    def test_default_host_is_loopback(self):
        self.assertEqual(Config.host, "127.0.0.1")
        hosts = re.findall(r"LOGSYNC_HOST:-([^}]+)\}", (HERE / "Dockerfile").read_text())
        self.assertEqual(hosts, ["127.0.0.1"])

    def test_no_cross_origin_access(self):
        # A source check, because fastapi is not in the Bazel requirements.
        source = (HERE / "app/main.py").read_text()
        self.assertFalse("CORS" in source, "app/main.py gives access to other origins")


if __name__ == "__main__":
    unittest.main()
