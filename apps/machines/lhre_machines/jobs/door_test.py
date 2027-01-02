"""What goes through the door of agentd, and what does not. CONTRACT.md, "Socket calls", has the fields."""

import json
import time
import unittest

from lhre_machines.jobs import door

GOOD = {
    "submit": {"title": "Gate laps", "command": ["bash", "-c", "a\nb"], "cwd": "/home/ada", "env": {"A": "", "BASH_FUNC_x%%": "() {\n}"},
               "after": ["hil-4"], "needs": {"threads": 4, "memory": 10**9, "gpu": False, "exclusive": None}, "refs": ["#5"], "now": False,
               "end": {"kind": "declared", "low": 1798480800, "high": 1798480800.5, "basis": None}, "production": False},
    "adopt": {"pid": 7660, "container": None, "title": "x"}, "shell": {"title": "x", "cwd": "/"}, "status": {},
    "list": {"states": ["queued", "failed"], "limit": 100}, "get": {"id": "telem-server-430"}, "wait": {"id": "hil-1", "timeout": 299.7},
    "log": {"id": "hil-1", "offset": -4096}, "stop": {"id": "hil-1"}, "pause": {"id": "hil-1"}, "resume": {"id": "hil-1"},
    "start_now": {"id": "hil-1"}, "set_end": {"id": "hil-1", "end": {"kind": "indefinite"}, "stop_at_end": True},
    "mark": {"machine": "red-mesa", "state": "closed", "until_at": None, "until_kind": "unknown"},
    "leave": {"now": True},
    "host": {"state": "free", "max_memory": 2.2e11}, "ci_start": {"job": "test", "run": "1", "ref": "main", "actor": "ada"},
    "ci_end": {"conclusion": "success", "run": 12},
}


def check(op="get", args=None, **more):
    return door.check(json.dumps({"op": op, "args": args, **more}))


class Door(unittest.TestCase):
    def refused(self, *words, line=None, **request):
        with self.assertRaises(door.Refused) as found:
            door.check(line) if line is not None else check(**request)
        text = f"{found.exception} {found.exception.hint}"
        self.assertLess(len(text), 900)
        for word in words:
            self.assertIn(word, text)

    def test_each_call_goes_through_with_all_its_fields(self):
        self.assertEqual(set(GOOD), set(door.OPS))
        for op, args in GOOD.items():
            with self.subTest(op):
                request = check(op, args, person="Ada Park", why=None)
                self.assertEqual({name: request.args[name] for name in args if name not in ("needs", "end")},
                                 {name: value for name, value in args.items() if name not in ("needs", "end")})
                self.assertEqual((request.op, request.person, request.why), (op, "Ada Park", None))
                self.assertTrue(all(name in request.args for name in args))
        # Each field exists behind the door, so nothing there has to look for it.
        self.assertEqual(check("list").args, {"states": None, "limit": None})
        self.assertEqual(check("submit", {"needs": {}}).args["needs"], dict.fromkeys(("threads", "memory", "gpu", "exclusive", "spare")))

    def test_a_field_with_another_form_is_refused_by_its_name(self):
        for op, args, name in [
                ("adopt", {"pid": "../../home/ada/x"}, "args.pid"), ("adopt", {"pid": 7.0}, "args.pid"), ("adopt", {"pid": True}, "args.pid"),
                ("adopt", {"pid": 0}, "args.pid"), ("adopt", {"pid": -1}, "args.pid"), ("adopt", {"pid": 2**22 + 1}, "args.pid"),
                ("adopt", {"container": "x/json HTTP/1.0\r\n"}, "args.container"), ("adopt", {"container": "-x"}, "args.container"),
                ("adopt", {"container": "ok\n"}, "args.container"), ("get", {"id": "hil-1\n"}, "args.id"), ("get", {"id": "hil"}, "args.id"),
                ("get", {"id": f"hil-{'9' * 10}"}, "args.id"), ("get", {"id": "hil-\u0661"}, "args.id"), ("get", {"id": "h\u00eel-1"}, "args.id"), ("get", {"id": 430}, "args.id"),
                ("get", {}, "args.id is missing"), ("list", {"limit": -1}, "args.limit"), ("list", {"limit": 101}, "args.limit"),
                ("list", {"states": "queued"}, "args.states"), ("list", {"states": ["done"]}, "args.states[0]"),
                ("log", {"id": "hil-1", "offset": 1.5}, "args.offset"), ("wait", {"id": "hil-1", "timeout": -1}, "args.timeout"),
                ("wait", {"id": "hil-1", "timeout": "1"}, "args.timeout"), ("mark", {"state": "gone"}, "args.state"), ("mark", {}, "args.state"),
                ("mark", {"state": "open", "machine": "a/b"}, "args.machine"), ("mark", {"state": "open", "until_at": "soon"}, "args.until_at"),
                ("host", {"state": "away"}, "args.state"), ("host", {"state": "free", "max_memory": "all"}, "args.max_memory"),
                ("host", {"state": "free", "max_memory": 0}, "args.max_memory"), ("set_end", {"id": "hil-1", "end": "never"}, "args.end"),
                ("set_end", {"id": "hil-1", "end": {"kind": "declared", "high": "5"}}, "args.end.high"),
                ("set_end", {"id": "hil-1", "end": {"kind": "declared", "high": 5, "low": []}}, "args.end.low"),
                ("submit", {"title": {"tag": "script"}}, "args.title"), ("submit", {"command": "true"}, "args.command"),
                ("submit", {"command": ["a", 1]}, "args.command[1]"), ("submit", {"command": ["a\0b"]}, "args.command[0]"),
                ("submit", {"cwd": "work"}, "args.cwd"), ("submit", {"cwd": "/a\0b"}, "args.cwd"), ("submit", {"env": []}, "args.env"),
                ("submit", {"env": {"A": 1}}, "args.env.A"), ("submit", {"env": {"A=B": "x"}}, "args.env"), ("submit", {"env": {"": "x"}}, "args.env"),
                ("submit", {"needs": {"threads": 0}}, "args.needs.threads"), ("submit", {"needs": {"threads": 1.5}}, "args.needs.threads"),
                ("submit", {"needs": {"threads": True}}, "args.needs.threads"), ("submit", {"needs": {"memory": 1e9}}, "args.needs.memory"),
                ("submit", {"needs": {"gpu": 1}}, "args.needs.gpu"), ("submit", {"personal": "yes"}, "args.personal"),
                ("submit", {"after": ["hil-1"] * 51}, "args.after"), ("submit", {"after": ["../x"]}, "args.after[0]"),
                ("submit", {"refs": "#5"}, "args.refs"), ("leave", {"now": "yes"}, "args.now"), ("ci_start", {"run": "1; rm"}, "args.run")]:
            with self.subTest(op=op, args=args):
                self.refused(name, op=op, args=args)
        self.refused("person", op="get", args={"id": "hil-1"}, person={"a": 1})
        self.refused("why", op="get", args={"id": "hil-1"}, why=[1])

    def test_a_field_that_does_not_exist_is_refused_by_its_name(self):
        self.refused("'uid'", "title", op="submit", args={"uid": 0})
        self.refused("'cpus'", "threads", op="submit", args={"needs": {"cpus": 4}})
        self.refused("'peer'", line='{"op": "status", "peer": {"uid": 0}}')
        self.refused("op", "submit", op="_new")
        self.refused("op", op=["get"])
        self.refused("op", line="{}")

    def test_what_is_no_request_at_all(self):
        for line in (b"", b"hello", b"[]", b"7", b"null", b'{"op": "get"', b"\xff\xfe", b'"get"', b"9" * 5000):
            with self.subTest(line):
                self.refused(line=line)

    def test_a_value_in_a_value_in_a_value(self):
        """58,000 lists in each other passed the JSON reader, and the next use of them ended agentd."""
        deep = "[" * 58_000 + "]" * 58_000
        for line in (f'{{"op": "status", "why": {deep}}}', f'{{"op": "status", "args": {deep}}}', f'{{"op": "submit", "args": {{"env": {deep}}}}}', deep,
                     f'{{"op": {deep}}}'):
            self.refused(line=line)

    def test_numbers_that_json_or_python_cannot_hold(self):
        for number in ("NaN", "Infinity", "1e999", "-1e999", "1" + "0" * 4000):
            with self.subTest(number[:9]):
                self.refused("args.until_at", line=f'{{"op": "mark", "args": {{"state": "open", "until_at": {number}}}}}')
                self.refused("args.limit", line=f'{{"op": "list", "args": {{"limit": {number}}}}}')

    def test_texts_are_cut_and_clean(self):
        request = check("submit", {"title": " a\x1b[2J\n b\u202e\u200bc\x9b ", "agent": "x" * 999}, person="Ada\tPark\0", why="y" * 9999)
        self.assertEqual((request.args["title"], request.args["agent"], request.person, len(request.why)), ("a [2J b c", "x" * 40, "Ada Park", 400))
        self.assertEqual(door.check(b'{"op": "submit", "args": {"title": "a\\ud800b"}}').args["title"], "a?b")
        self.assertIsNone(check("submit", {"title": " \n "}).args["title"])
        self.assertEqual(check("submit", {"title": "Zo\u00eb \u6f22\u5b57 \U0001f600"}).args["title"], "Zo\u00eb \u6f22\u5b57 \U0001f600")

    def test_the_largest_request_takes_no_time(self):
        start = time.process_time()
        self.refused(op="submit", args={"title": "a" * 3_000_000, "command": ["x"] * 300_000, "cwd": "/" * 5000})
        check("submit", {"title": " " * 3_000_000, "env": {f"A{n}": "b" for n in range(50_000)}})
        self.assertLess(time.process_time() - start, 2)


if __name__ == "__main__":
    unittest.main()
