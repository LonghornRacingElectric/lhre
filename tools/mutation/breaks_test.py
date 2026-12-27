"""Which breaks breaks.py finds in each language."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import breaks


def broken_texts(path, source):
    """The whole file after each break, so a wrong offset shows."""
    data = source.encode()
    return [b.apply(data).decode() for b in breaks.find(path, data)]


class OneBreakOfEachKind(unittest.TestCase):
    def assert_breaks(self, path, source, *expected):
        self.assertCountEqual(broken_texts(path, source), expected)

    def test_a_compare_moves_its_limit(self):
        self.assert_breaks("a.py", "x = a < b\n", "x = a <= b\n")
        self.assert_breaks("a.py", "x = a >= b\n", "x = a > b\n")
        self.assert_breaks("a.py", "x = a == b\n", "x = a != b\n")
        self.assert_breaks("a.ts", "const x = a === b;\n", "const x = a !== b;\n")

    def test_a_sum_and_a_product_swap(self):
        self.assert_breaks("a.go", "package a\n\nvar x = a - b\n", "package a\n\nvar x = a + b\n")
        self.assert_breaks("a.rs", "const X: f32 = A * B;\n", "const X: f32 = A / B;\n")

    def test_and_swaps_with_or(self):
        self.assert_breaks("a.cpp", "bool x = a && b;\n", "bool x = a || b;\n")
        self.assert_breaks("a.py", "x = a or b\n", "x = a and b\n")

    def test_a_not_goes_away(self):
        self.assert_breaks("a.cpp", "bool x = !a;\n", "bool x = a;\n")
        self.assert_breaks("a.py", "x = not a\n", "x = a\n")

    def test_a_flag_flips(self):
        self.assert_breaks("a.cpp", "bool x = true;\n", "bool x = false;\n")
        self.assert_breaks("a.py", "x = False\n", "x = True\n")

    def test_a_number_grows_by_one_and_keeps_its_suffix(self):
        self.assert_breaks("a.cpp", "float x = 2.5f;\n", "float x = 3.5f;\n")
        self.assert_breaks("a.cpp", "int x = 1'000u;\n", "int x = 1001u;\n")
        self.assert_breaks("a.cpp", "int x = 0x0F;\n", "int x = (0x0F + 1);\n")
        self.assert_breaks("a.py", "x = 1e-3\n", "x = (1e-3 + 1)\n")

    def test_a_statement_goes_away(self):
        self.assert_breaks("a.cpp", "void f() { stop(); }\n", "void f() {  }\n")
        self.assert_breaks("a.py", "def f():\n    self.on = on\n", "def f():\n    pass\n")
        self.assert_breaks("a.go", "package a\n\nfunc f() { x = y }\n", "package a\n\nfunc f() {  }\n")
        self.assert_breaks("a.rs", "fn f() { stop(); }\n", "fn f() {  }\n")

    def test_a_branch_is_never_taken(self):
        self.assert_breaks("a.py", "if ready:\n    x = y\n", "if False:\n    x = y\n", "if ready:\n    pass\n")
        self.assert_breaks("a.cpp", "void f() { if (a) return; }\n", "void f() { if (false) return; }\n")
        self.assert_breaks("a.go", "package a\n\nfunc f() { if a { return } }\n",
                           "package a\n\nfunc f() { if false { return } }\n")  # fmt: skip
        self.assert_breaks("a.tsx", "function f() { if (a) return; }\n",
                           "function f() { if (false as boolean) return; }\n")  # fmt: skip

    def test_what_a_button_does_is_not_a_size(self):
        self.assert_breaks("a.tsx", "const x = <a onClick={() => go(3)} />;\n",
                           "const x = <a onClick={() => go(4)} />;\n")  # fmt: skip


class NoBreakThatNoTestCouldCatch(unittest.TestCase):
    def assert_none(self, path, source):
        self.assertEqual(broken_texts(path, source), [])

    def test_text_and_comments(self):
        self.assert_none("a.py", '"""a < 1"""\nx = "a < 1"  # b < 2\n')
        self.assert_none("a.py", 'x = "a" + b\n')
        self.assert_none("a.cpp", '// a < 1\nconst char* x = "a < 1";\n')

    def test_a_size_on_the_screen(self):
        self.assert_none("a.tsx", "const x = <a style={{ top: 3 }} b={[1, 2]} />;\n")

    def test_logs(self):
        self.assert_none("a.py", "def f():\n    self.get_logger().info('x', 1)\n    print(1)\n")
        self.assert_none("a.cpp", "void f() { logger_.Info(\"x\", 1); RCLCPP_WARN(l, \"x\", 1); }\n")
        self.assert_none("a.ts", "function f() { console.log(1); }\n")

    def test_a_name_that_ends_in_log_is_code(self):
        self.assertEqual(broken_texts("a.py", "def f():\n    catalog.sync()\n"), ["def f():\n    pass\n"])
        self.assert_none("a.py", "def f():\n    self.can_log.write(1)\n")

    def test_a_call_that_only_starts_like_a_log_is_code(self):
        self.assertEqual(broken_texts("a.py", "def f():\n    login(user)\n"), ["def f():\n    pass\n"])

    def test_templates_includes_and_enumerators(self):
        self.assert_none("a.cpp", "#include <array>\nstd::array<int, 4> x;\nenum E { kA = 1 };\n")

    def test_compile_time_checks(self):
        self.assert_none("a.cpp", "static_assert(sizeof(int) == 4);\n")
        self.assert_none("a.cpp", "void f() { if constexpr (kBig) return; }\n")

    def test_rust_tests_in_the_same_file(self):
        self.assert_none("a.rs", "#[cfg(test)]\nmod tests { fn f() { assert!(1 < 2); } }\n")

    def test_the_main_guard_of_a_script(self):
        self.assert_none("a.py", 'if __name__ == "__main__":\n    main(1)\n')


class LineNumbers(unittest.TestCase):
    def test_a_break_names_the_line_of_its_own_token(self):
        found = breaks.find("a.py", b"x = (\n    a\n    < b\n)\n")
        self.assertEqual([(b.line, str(b)) for b in found], [(3, "a.py:3: `<` -> `<=`")])

    def test_text_that_is_not_ascii_does_not_move_a_break(self):
        self.assertEqual(broken_texts("a.py", "x = '°'\ny = a < b\n"), ["x = '°'\ny = a <= b\n"])


if __name__ == "__main__":
    unittest.main()
