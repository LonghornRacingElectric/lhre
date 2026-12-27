"""The CAN page is what people read when they wire a board or decode a frame.
doc_hook.py has its own small parser, because the docs build has no protobuf.
This test compares the page with the real parser, for the spec of the car."""

import csv
import io
import pathlib
import re
import sys
import textwrap
import unittest

from runfiles import Runfiles

from lib.spec.ir import loader
from tools.spec import doc_hook

FILES = [pathlib.Path(Runfiles.Create().Rlocation(path)) for path in sys.argv[1:]]


def rows(section):
    """The cells of each table row, without the header and the line below it."""
    # A pipe that belongs to a text is escaped.
    lines = [line for line in section.splitlines() if line.startswith("| ")][2:]
    return [[cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]] for line in lines]


class CanPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = loader.load(FILES)
        root = next(path.parent for path in FILES if path.name == "buses.textproto")
        cls.page = doc_hook.generate_markdown(doc_hook.load_can_spec(str(root)))

    def section(self, start, end="\n## "):
        self.assertIn(start, self.page)
        return self.page.split(start, 1)[1].split(end, 1)[0]

    def test_lists_every_message_with_its_ids_bus_and_rate(self):
        expected = []
        for _, m in sorted(self.spec.messages(), key=lambda pair: pair[1].can_id):
            count = m.quantity or 1
            ids = [m.can_id] if count == 1 else [m.can_id, m.can_id + count - 1]
            expected.append([
                "`" + "..".join(f"0x{i:03X}" for i in ids) + "`", "`" + "..".join(map(str, ids)) + "`", m.name,
                f"`{m.from_board}`", f"`{', '.join(m.to_boards)}`", f"`{m.bus}`", f"{m.dlc}B",
                f"{m.frequency_hz:.1f} Hz" if m.frequency_hz else "Aperiodic", str(count),
            ])
        listed = rows(self.section("## Message Directory"))
        for row in listed:
            row[2] = re.match(r"\[`(\w+)`\]", row[2])[1]
        self.assertGreater(len(expected), 50)
        self.assertEqual([row[:9] for row in listed], expected)

    def test_describes_each_signal_as_the_firmware_packs_it(self):
        for _, m in self.spec.messages():
            listed = rows(self.section(f"### `{m.name}` {{:", "\n### ") if m.signal else "")
            expected = []
            for s in m.signal:
                e, kind = s.encoding, s.logical.WhichOneof("kind")
                value = {
                    "physical": f"Physical ({'signed' if e.sign else 'unsigned'})",
                    "enum_type": f"Enum ([`{s.logical.enum_type}`]",
                    "boolean": "Boolean",
                    "bitfield": f"Bitfield ([`{s.logical.bitfield.bitfield_type}`]",
                }[kind]
                expected.append((
                    f"`{s.name}`", e.start_bit, e.bit_length, "BIG_ENDIAN" if e.byte_order else "LITTLE_ENDIAN", value,
                    e.scale or 1.0, e.offset, s.logical.physical.unit or "-",
                    (s.telemetry.group, s.telemetry.field, s.telemetry.id) if s.HasField("telemetry") else None,
                    e.mux_value if e.muxed else None, s.logical.mux_selector,
                ))
            actual = []
            for name, start, length, order, value, scale, offset, _, unit, telemetry, _ in listed:
                bound = re.match(r"`(\w+)\.(\w+)` \(#(\d+)\)", telemetry)
                mux = re.search(r"\*\(Mux: (\d+)\)\*", value)
                actual.append((
                    name, int(start), int(length), order, re.match(r"[^(]+(\(\w+\)|\(\[`\w+`\])?", value)[0].strip(),
                    float(scale), float(offset), unit, (bound[1], bound[2], int(bound[3])) if bound else None,
                    int(mux[1]) if mux else None, "*(Mux Selector)*" in value,
                ))
            with self.subTest(message=m.name):
                self.assertEqual(actual, expected)

    def test_gives_the_number_of_each_enum_value_and_the_place_of_each_flag(self):
        types = [spec_file for spec_file in self.spec.files.values() if spec_file.enum_type]
        self.assertTrue(types)
        for spec_file in types:
            for enum in spec_file.enum_type:
                listed = [row[:2] for row in rows(self.section(f"### Enum `{enum.name}` {{:", "\n### "))]
                self.assertEqual(listed, [[f"`{v.name}`", f"`{v.number}`"] for v in enum.value], enum.name)
            for flags in spec_file.bitfield_type:
                listed = [row[:2] for row in rows(self.section(f"### Bitfield `{flags.name}` {{:", "\n###").split("\n## ")[0])]
                self.assertEqual(listed, [[str(i), f"`{bit.name}`"] for i, bit in enumerate(flags.bit)], flags.name)

    def test_shows_which_telemetry_ids_are_free_and_which_are_used_up(self):
        expected = [
            [f"`{g.name}`", f"`{g.next_free_id}`", ", ".join(map(str, g.reserved_ids)) or "*None*"]
            for _, g in sorted(self.spec.groups(), key=lambda pair: pair[1].name)
        ]
        self.assertEqual([row[:3] for row in rows(self.section("## Telemetry Groups & Ledgers"))], expected)

    def test_a_description_with_a_comma_or_a_pipe_stays_in_its_cell(self):
        message = doc_hook.parse_textproto(
            'message { name: "A" can_id: 5 bus: "Critical" description: "on | off, or \\"stuck\\"" }')["message"][0]
        page = doc_hook.generate_markdown(
            {"messages": [message], "buses": {}, "enums": {}, "bitfields": {}, "groups": {}})
        self.assertEqual(rows(page.split("## Message Directory")[1].split("## Raw")[0])[0][9], 'on \\| off, or "stuck"')
        exported = page.split("```csv\n")[1].split("```")[0]
        self.assertEqual(list(csv.reader(io.StringIO(textwrap.dedent(exported))))[1][9], 'on | off, or "stuck"')


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
