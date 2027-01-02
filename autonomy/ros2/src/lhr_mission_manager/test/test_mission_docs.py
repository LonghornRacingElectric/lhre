"""
The commands in the docs are ones that mission_command has.

CI's Docs job also runs this file alone, without ROS, because a change to a page
skips the autonomy jobs. So it reads the commands from the source of the tool.
"""

import ast
from pathlib import Path
import re
import unittest

PACKAGE = Path(__file__).resolve().parents[1]
AUTONOMY = PACKAGE.parents[2]


def tool_commands():
    """Return the keys of PERIOD_S in mission_command.py."""
    source = (PACKAGE / 'lhr_mission_manager/mission_command.py').read_text(encoding='utf-8')
    (period,) = [
        node.value for node in ast.parse(source).body
        if isinstance(node, ast.Assign) and node.targets[0].id == 'PERIOD_S']
    return set(ast.literal_eval(period))


class DocsTest(unittest.TestCase):
    """Every page under autonomy/."""

    def test_the_docs_give_no_command_that_can_miss_the_manager(self):
        commands = []
        for page in AUTONOMY.rglob('*.md'):
            text = page.read_text(encoding='utf-8')
            commands += re.findall(r'mission_command (\w+)', text)
            self.assertNotRegex(
                text, r'ros2 topic pub .*/lhr/mission/(go|emergency|reset|select)', str(page))
        self.assertEqual(set(commands), tool_commands())


if __name__ == '__main__':
    unittest.main()
