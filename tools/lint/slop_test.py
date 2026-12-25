import unittest

from tools.lint.slop import MIN_STATEMENTS, copies, count_words, unused


def function(name, arg="rows", extra="", size=MIN_STATEMENTS, mark=""):
    body = "".join(f"    total_{i} = {arg}[{i}] + {i}\n" for i in range(size - 1))
    return f"def {name}({arg}):{mark}\n{extra}{body}    return total_0\n"


class CopiesTest(unittest.TestCase):
    def test_a_copy_in_another_file_is_a_problem(self):
        found = copies({"a.py": function("load"), "b.py": function("load")})
        self.assertEqual(len(found), 1)
        self.assertIn("a.py:1 load is the same function as b.py:1 load", found[0])

    def test_new_names_and_a_docstring_do_not_hide_a_copy(self):
        renamed = function("read", arg="table", extra='    """Read it."""\n').replace("total_", "value_")
        self.assertEqual(len(copies({"a.py": function("load"), "b.py": renamed})), 1)

    def test_another_number_is_another_function(self):
        self.assertEqual(copies({"a.py": function("load"), "b.py": function("load").replace("+ 3", "+ 4")}), [])

    def test_another_global_is_another_function(self):
        calls = {name: function("load").replace("return total_0", f"return {name}(total_0)") for name in ("open_a", "open_b")}
        self.assertEqual(copies({"a.py": calls["open_a"], "b.py": calls["open_b"]}), [])

    def test_a_short_function_is_not_a_problem(self):
        short = function("load", size=MIN_STATEMENTS - 1)
        self.assertEqual(copies({"a.py": short, "b.py": short}), [])

    def test_a_mark_with_a_reason_allows_one_copy_and_no_more(self):
        marked = function("load", mark="  # copy-ok: this image cannot import the other one")
        self.assertEqual(copies({"a.py": function("load"), "b.py": marked}), [])
        self.assertEqual(len(copies({"a.py": function("load"), "b.py": marked, "c.py": function("load")})), 1)

    def test_a_mark_needs_a_reason(self):
        bare = function("load", mark="  # copy-ok:")
        self.assertEqual(len(copies({"a.py": function("load"), "b.py": bare})), 1)

    def test_a_mark_that_is_not_needed_is_a_problem(self):
        found = copies({"a.py": function("load", mark="  # copy-ok: old reason")})
        self.assertEqual(found, ["a.py:1 has a copy-ok mark, but it is not a copy. Delete the mark."])

    def test_a_copy_of_a_nested_function_is_a_problem(self):
        nested = "def outer(limit):\n" + "".join(f"    {line}\n" for line in function("load").splitlines()) + "    return load\n"
        self.assertEqual(len(copies({"a.py": nested, "b.py": function("load")})), 1)


class UnusedTest(unittest.TestCase):
    def names(self, sources, **other):
        found = unused(sources, count_words([*sources.values(), *other.values()]))
        return [problem.split(" ")[1] for problem in found]

    def test_a_function_method_or_class_that_nothing_names_is_a_problem(self):
        source = "def lonely():\n    pass\n\nclass Alone:\n    def quiet(self):\n        pass\n"
        self.assertEqual(self.names({"a.py": source}), ["lonely", "Alone", "quiet"])

    def test_a_use_in_any_file_counts(self):
        source = {"a.py": "def helper():\n    pass\n"}
        self.assertEqual(self.names(source, script="python -c 'import a; a.helper()'"), [])

    def test_names_that_others_call_are_left_out(self):
        source = (
            "@app.route\ndef page():\n    pass\n\ndef test_it():\n    pass\n\ndef on_files():\n    pass\n\n"
            "class Handler(Base):\n    def do_GET(self):\n        pass\n\nclass Used:\n    def __len__(self):\n        return 0\n\nUsed()\n"
        )
        self.assertEqual(self.names({"a.py": source}), [])

    def test_a_mark_needs_a_reason_and_a_use_for_it(self):
        words = count_words(["later later", "lonely"])
        self.assertEqual(unused({"a.py": "def lonely():  # unused-ok: the car calls it\n    pass\n"}, words), [])
        self.assertEqual(len(unused({"a.py": "def lonely():  # unused-ok:\n    pass\n"}, words)), 1)
        stale = unused({"a.py": "def later():  # unused-ok: old reason\n    pass\n"}, words)
        self.assertEqual(stale, ["a.py:1 has an unused-ok mark, but it is used. Delete the mark."])


if __name__ == "__main__":
    unittest.main()
