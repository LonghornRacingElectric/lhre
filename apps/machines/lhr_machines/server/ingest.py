"""What a machine may send: its token, the size of a batch, and who may send which record.

Each record is checked here, before it is stored. So a bad record from one machine cannot break
the answers about all the others. `fields.py` has the fields.
"""

import hmac
import json
import re
import zlib

from .. import contract
from ..contract import Invalid
from . import fields

BODY = 4 << 20
UNPACKED = 8 << 20
RECORDS = 2000


class TooLarge(Invalid):
    """The sender can try again with a smaller batch."""


# The name of the Slack bot, which has a token like a machine.
BOT = "bot"


def machine_of(tokens, header):
    """The name that belongs to the token of an Authorization header, or None."""
    given, found = (header or "").removeprefix("Bearer ").encode(), None
    for name, token in tokens.items():
        # Compare with all tokens, so that the time says nothing about one of them.
        if hmac.compare_digest(token.encode(), given):
            found = name
    return found


def read_body(data):
    """The JSON object of a batch. A machine packs it with gzip, and the bot does not."""
    if data[:2] == b"\x1f\x8b":
        unpack = zlib.decompressobj(wbits=31)
        try:
            data = unpack.decompress(data, UNPACKED)
        except zlib.error as error:
            raise Invalid("the body is not gzip") from error
        if len(data) == UNPACKED:
            raise TooLarge(f"the body has more than {UNPACKED} bytes")
        if not unpack.eof:
            raise Invalid("the body is cut off")
    try:
        # Python refuses a number with thousands of digits, and that would refuse the whole batch.
        body = json.loads(data, parse_int=lambda digits: int(digits) if len(digits) < 20 else None)
    except (ValueError, RecursionError) as error:
        raise Invalid(f"the body is not JSON: {error}") from error
    if not isinstance(body, dict) or not isinstance(body.get("records"), list):
        raise Invalid("the body needs a list of records")
    if len(body["records"]) > RECORDS:
        raise TooLarge(f"the batch has more than {RECORDS} records")
    if not isinstance(body.get("want", []), list):
        raise Invalid("`want` is not a list")
    return body


def check(entry, sender, machines, now):
    """(kind, record) of one entry, or Invalid. The record has each field of the table and no other.

    `machines` has the names that a mark may use, each with True if people sit at that machine.
    """
    kind, record = (entry.get("kind"), entry.get("record")) if isinstance(entry, dict) else (None, None)
    if not isinstance(kind, str) or kind not in fields.RECORDS or not isinstance(record, dict):
        raise Invalid("an entry needs a known kind and a record")
    machine = record.get("machine")
    if kind == "mark":
        if not isinstance(machine, str) or machine not in machines:
            raise Invalid(f"mark: no machine has the name {machine!r}")
        if machines.get(sender) and machine != sender:
            # Anybody who sits at that computer can read its token.
            raise Invalid(f"mark: {sender} can mark only itself")
    elif machine != sender:
        raise Invalid(f"{kind}: {sender} cannot send a record of {machine!r}")
    if kind == "people" and sender != BOT:
        raise Invalid(f"people: only {BOT} can send them")
    record = fields.clean(kind, fields.RECORDS[kind], record, now)
    if kind == "sample":
        contract.check_sample(record)
    if kind == "job":
        if not re.fullmatch(re.escape(sender) + r"-[0-9]{1,12}", record["id"]):
            raise Invalid(f"job {record['id']!r}: the number does not belong to {sender}")
        # A job that ended at an impossible time has ended all the same.
        record["ended_at"] = (record["ended_at"] or now) if record["state"] in contract.ENDED else None
    return kind, record
