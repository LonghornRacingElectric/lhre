"""Passes the words of the program on the screens of the Beam machine to agentd, and the answers back.

    wsl.exe -d NAME -u root -- python3 -m lhre_machines.beam_link

One JSON line in, one JSON line out, as in CONTRACT.md, "A computer that people sit at". It prints
nothing else, and ends when the input ends. A line that failed gives `{"error": "..."}`.
"""

import json
import sys

from lhre_machines.cli.link import NoContact, ask
from lhre_machines.cli.words import Refused


def answer(line):
    """What to say back to one line."""
    try:
        # With a UTF-8 console, .NET starts the pipe with a byte order mark.
        words = json.loads(line.removeprefix("\ufeff"))
        if not isinstance(words, dict):
            raise ValueError("it is not an object")
        return ask("host", words, seconds=10)
    except ValueError as error:
        return {"error": f"I cannot read this line: {error}"}
    except (NoContact, Refused) as error:
        return {"error": str(error)}


def main(lines, out):
    for line in lines:
        if line.strip():  # Windows ends a line with \r\n
            out.write(json.dumps(answer(line)) + "\n")
            out.flush()


if __name__ == "__main__":
    main(sys.stdin, sys.stdout)
