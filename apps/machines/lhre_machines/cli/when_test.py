import datetime
import unittest

from lhre_machines.cli import when
from lhre_machines import contract
from lhre_machines.contract import Invalid

CST, CDT = (datetime.timezone(datetime.timedelta(hours=-hours)) for hours in (6, 5))


def austin(*numbers, zone=CST):
    """UTC seconds for a clock time in Austin. Winter is 6 h behind UTC, and summer is 5 h."""
    return int(datetime.datetime(*numbers, tzinfo=zone).timestamp())


NOW = austin(2026, 12, 31, 19, 30)


class Ends(unittest.TestCase):
    def test_a_clear_time_is_read_in_austin(self):
        for text, at in [
            ("Jan 4 18:00", austin(2027, 1, 4, 18)),
            ("Jan 4, 6 PM", austin(2027, 1, 4, 18)),
            ("4 January 06:05", austin(2027, 1, 4, 6, 5)),
            ("20:00", austin(2026, 12, 31, 20)),
            ("8:15 pm", austin(2026, 12, 31, 20, 15)),
            ("2027-07-04 18:00", austin(2027, 7, 4, 18, zone=CDT)),
            ("2027-01-04T18:00Z", austin(2027, 1, 4, 12)),
            ("Jul 4 2028 18:00", austin(2028, 7, 4, 18, zone=CDT)),
            ("+3h", NOW + 3 * 3600),
            ("1h30m", NOW + 5400),
            ("+2d", NOW + 2 * 86400),
            ("Jan 1 12:30 AM", austin(2027, 1, 1, 0, 30)),
            ("Jan 1 12 PM", austin(2027, 1, 1, 12)),
        ]:
            with self.subTest(text):
                self.assertEqual(when.parse_end(text, NOW), {"kind": "declared", "low": at, "high": at, "basis": None})

    def test_a_time_with_a_tilde_is_approximate(self):
        at = austin(2026, 12, 31, 22)
        self.assertEqual(when.parse_end("~22:00", NOW), {"kind": "approximate", "low": at, "high": at, "basis": None})
        self.assertEqual(when.parse_end("~Jan 4", NOW), {
            "kind": "approximate", "low": austin(2027, 1, 4), "high": austin(2027, 1, 4, 23, 59), "basis": None})

    def test_never_has_no_time(self):
        self.assertEqual(when.parse_end("never", NOW), {"kind": "indefinite", "low": None, "high": None, "basis": None})

    def test_what_can_be_read_in_two_ways_is_refused(self):
        for text, help_ in [
            ("1/4 18:00", "month"), ("8:00", "20:00"), ("Jan 4 6", "AM or PM"), ("Jan 4", "~Jan 4"), ("12 AM", "23:59"),
            ("Nov 7 2027 01:30", "clock changes"), ("Mar 14 02:30", "clock changes"), ("tomorrow", "Jan 4 18:00"),
            ("", "Jan 4 18:00"),
        ]:
            with self.subTest(text), self.assertRaisesRegex(Invalid, help_):
                when.parse_end(text, NOW)

    def test_a_time_that_is_over_is_refused(self):
        for text in ["19:30", "Dec 31 19:30", "Dec 30 18:00", "~Dec 30", "2026-12-31 19:29", "+0h"]:
            with self.subTest(text), self.assertRaisesRegex(Invalid, "over"):
                when.parse_end(text, NOW)
        self.assertEqual(when.parse_end("19:31", NOW)["low"], NOW + 60)

    def test_a_time_far_away_is_refused(self):
        for text in ["+99999999d", f"+{'9' * 400}d", "+733d", "~+733d", "Jan 4 2031 18:00", "9999-12-31 23:59"]:
            with self.subTest(text[:20]), self.assertRaisesRegex(Invalid, "more than 2 years away"):
                when.parse_end(text, NOW)
        self.assertEqual(when.parse_end("+731d", NOW)["high"], NOW + 731 * 86400)  # two years with a leap day

    def test_a_time_that_does_not_exist_is_refused(self):
        for text in ["Feb 30 10:00", "Jan 4 24:30", "13 PM", "Jan 4 18:60"]:
            with self.subTest(text), self.assertRaisesRegex(Invalid, "exist"):
                when.parse_end(text, NOW)

    def test_the_error_for_a_time_of_today_gives_the_words_for_tomorrow(self):
        with self.assertRaisesRegex(Invalid, '"Jan 1 08:00"'):
            when.parse_end("08:00", NOW)


class Durations(unittest.TestCase):
    def test_durations(self):
        for text, seconds in [("9m", 540), ("90s", 90), ("1h30m", 5400), ("1.5h", 5400), ("2d", 172800)]:
            self.assertEqual(when.parse_duration(text), seconds)
        for text in ["9", "", "+", "m", "1:30", "99999d", "9" * 400 + "h"]:
            with self.subTest(text), self.assertRaises(Invalid):
                when.parse_duration(text)

    def test_sizes(self):
        self.assertEqual([when.parse_size(text) for text in ("16G", "1.5 GB", "500M")], [16 << 30, 3 << 29, 500 << 20])
        for text in ("16", "G", "16K", "9" * 400 + "G"):
            with self.subTest(text), self.assertRaises(Invalid):
                when.parse_size(text)
        self.assertEqual([contract.size(number) for number in (1.24e12, 64e9, 10 << 30, 10.6e9, 1 << 30, 8e8, 9)],
                         ["1.1 TB", "60 GB", "10 GB", "9.9 GB", "1.0 GB", "763 MB", "1 MB"])

    def test_spent(self):
        self.assertEqual([when.spent(seconds) for seconds in (40, 89, 90, 3600, 7620, 48 * 3600, 90 * 3600)],
                         ["40 s", "89 s", "2 min", "1 h", "2 h 7 min", "2 days", "3 days 18 h"])


class Words(unittest.TestCase):
    def test_how_an_end_reads(self):
        def end(kind, low=None, high=None):
            return when.end({"kind": kind, "low": low, "high": high, "basis": None}, NOW)

        late, soon = austin(2026, 12, 31, 20, 59), austin(2026, 12, 31, 21, 18)
        self.assertEqual(end("estimate", late, soon), "ends 8:59 to 9:18 PM")
        self.assertEqual(end("estimate", late, austin(2027, 1, 1, 0, 5)), "ends 8:59 PM to Jan 1, 12:05 AM")
        self.assertEqual(end("declared", soon, soon), "ends 9:18 PM")
        self.assertEqual(end("approximate", austin(2027, 1, 4), austin(2027, 1, 4, 23, 59)), "ends about Jan 4")
        self.assertEqual(end("indefinite"), "has no end")
        self.assertEqual(end("indefinite", None, austin(2027, 1, 7, 19)), "has no end, you are asked again on Jan 7")
        self.assertEqual(end("unknown"), "end unknown")
        self.assertEqual(end("declared", NOW - 60, NOW - 60), "late, end was 7:29 PM")

    def test_a_number_that_is_no_time_reads_as_unknown(self):
        for at in (NOW + 99999999 * 86400, 1e300, float("inf"), float("nan"), -1e300, None, "x"):
            with self.subTest(at):
                self.assertEqual([when.clock(at), when.day(at, NOW), when.moment(at, NOW)], ["unknown"] * 3)
                self.assertEqual([when.span(at, NOW, NOW), when.span(NOW, at, NOW)], ["unknown"] * 2)
                for kind in ("declared", "approximate", "estimate"):
                    for low, high in ((at, at), (NOW + 60, at), (at, NOW + 60)):
                        self.assertEqual(when.end({"kind": kind, "low": low, "high": high, "basis": None}, NOW), "end unknown")
        self.assertEqual(when.end({"kind": "indefinite", "low": None, "high": 1e300, "basis": None}, NOW),
                         "has no end")
        self.assertEqual([when.spent(float("inf")), when.spent(float("nan"))], ["an unknown time"] * 2)

    def test_a_time_far_away_has_its_year(self):
        self.assertEqual(when.moment(austin(2028, 7, 4, 18, zone=CDT), NOW), "Jul 4 2028, 6:00 PM")
        self.assertEqual(when.moment(austin(2027, 7, 4, 18, zone=CDT), NOW), "Jul 4, 6:00 PM")


if __name__ == "__main__":
    unittest.main()
