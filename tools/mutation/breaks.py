"""Finds the breaks that a source file allows: one small change each.

It reads the syntax tree, not the text, so a `<` of a template, a `+` in a
string and a comment are not breaks. See README.md for the list of breaks.
"""

import dataclasses
import pathlib
import re

import tree_sitter
import tree_sitter_cpp
import tree_sitter_go
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_rust
import tree_sitter_typescript

_CPP = tree_sitter.Language(tree_sitter_cpp.language())
_JS = tree_sitter.Language(tree_sitter_javascript.language())
_TS = tree_sitter.Language(tree_sitter_typescript.language_typescript())
LANGUAGES = {
    ".c": _CPP,
    ".cc": _CPP,
    ".cpp": _CPP,
    ".h": _CPP,
    ".hpp": _CPP,
    ".go": tree_sitter.Language(tree_sitter_go.language()),
    ".js": _JS,
    ".mjs": _JS,
    ".py": tree_sitter.Language(tree_sitter_python.language()),
    ".rs": tree_sitter.Language(tree_sitter_rust.language()),
    ".ts": _TS,
    ".tsx": tree_sitter.Language(tree_sitter_typescript.language_tsx()),
}

SWAPS = {
    "<": "<=", "<=": "<", ">": ">=", ">=": ">",
    "==": "!=", "!=": "==", "===": "!==", "!==": "===",
    "&&": "||", "||": "&&", "and": "or", "or": "and",
    "+": "-", "-": "+", "*": "/", "/": "*",
}  # fmt: skip
_OPERATIONS = {
    "binary_expression", "comparison_operator", "boolean_operator", "binary_operator",
}  # fmt: skip
_NUMBERS = {
    "number_literal", "integer", "float", "number",
    "int_literal", "float_literal", "integer_literal",
}  # fmt: skip
_BOOLS = {"true": "false", "false": "true", "True": "False", "False": "True"}
# A break in here changes no behavior that a test could or should pin.
_SKIPPED = {
    "import_statement", "import_from_statement", "import_declaration",
    "preproc_include", "use_declaration", "attribute_item", "decorator",
    "static_assert_declaration", "assert_statement",
    "type_alias_declaration", "interface_declaration",
    "template_parameter_list", "template_argument_list",
}  # fmt: skip
_LOG = re.compile(
    r"(await )?(\w+(\.|::|->))*"
    r"(print|println!|eprintln!|printf|RCLCPP_\w+|(\w*_)?log_?|\w*logger_?|logging|console|get_logger\(\))"
    r"\s*(\(|\.|->)",
    re.IGNORECASE,
)


@dataclasses.dataclass(frozen=True)
class Break:
    path: str
    line: int
    start: int
    end: int
    old: str
    new: str

    def apply(self, source: bytes) -> bytes:
        return source[: self.start] + self.new.encode() + source[self.end :]

    def __str__(self) -> str:
        old = " ".join(self.old.split())
        if len(old) > 70:
            old = old[:67] + "..."
        return f"{self.path}:{self.line}: `{old}` -> `{self.new}`" if self.new else f"{self.path}:{self.line}: delete `{old}`"


def find(path: str, source: bytes) -> list[Break]:
    """All breaks of one file, in the order of the text."""
    suffix = pathlib.PurePath(path).suffix
    tree = tree_sitter.Parser(LANGUAGES[suffix]).parse(source)
    found: list[Break] = []

    def text(node) -> str:
        return source[node.start_byte : node.end_byte].decode(errors="replace")

    def add(start: int, end: int, line: int, new: str) -> None:
        old = source[start:end].decode(errors="replace")
        found.append(Break(path, line + 1, start, end, old, new))

    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if _is_skipped(node, text, suffix):
            continue
        stack.extend(reversed(node.children))
        line = node.start_point[0]
        kind = node.type
        if kind in _OPERATIONS and not any("string" in c.type for c in node.children):
            for child in node.children:
                if not child.is_named and child.type in SWAPS:
                    add(child.start_byte, child.end_byte, child.start_point[0], SWAPS[child.type])
        elif kind in _NUMBERS:
            add(node.start_byte, node.end_byte, line, _next_number(text(node)))
        elif text(node) in _BOOLS and node.child_count == 0 and kind != "identifier":
            add(node.start_byte, node.end_byte, line, _BOOLS[text(node)])
        elif kind in ("unary_expression", "not_operator") and node.children[0].type in ("!", "not"):
            add(node.start_byte, node.children[-1].start_byte, line, "")
        elif _is_deletable(node, text, suffix):
            add(node.start_byte, node.end_byte, line, "pass" if suffix == ".py" else "")
        if kind in ("if_statement", "if_expression"):
            _never(node, text, suffix, add)
    return sorted(set(found), key=lambda b: (b.start, b.end, b.new))


def _is_skipped(node, text, suffix) -> bool:
    if node.type in _SKIPPED:
        return True
    if node.type == "expression_statement" and _LOG.match(text(node)):
        return True
    if suffix == ".rs" and node.type == "mod_item":
        before = node.prev_sibling
        return before is not None and "cfg(test)" in text(before)
    if suffix == ".py" and node.type == "if_statement":
        return "__name__" in text(node.child_by_field_name("condition"))
    # A number in a JSX attribute is a size or a position. A person judges it
    # on the screen.
    if node.type == "number" and node.parent.type != "binary_expression":
        while (node := node.parent) and node.type != "arrow_function":
            if node.type == "jsx_attribute":
                return True
        return False
    # An enumerator's number is a name for a value, and CAN ids and layouts
    # come from the spec, which has its own lock.
    return node.type == "enumerator"


def _next_number(number: str) -> str:
    match = re.fullmatch(r"(\d[\d'_]*(\.\d*)?)([a-zA-Z]\w*)?", number)
    if not match or number.lower().startswith(("0x", "0b", "0o")):
        return f"({number} + 1)"
    digits = re.sub(r"['_]", "", match[1])
    bigger = str(float(digits) + 1) if "." in digits else str(int(digits) + 1)
    return bigger + (match[3] or "")


def _is_deletable(node, text, suffix) -> bool:
    if suffix == ".go" and node.type == "assignment_statement":
        return node.parent is not None and node.parent.type in ("block", "statement_list")
    if node.type != "expression_statement" or not node.named_children:
        return False
    first = node.named_children[0]
    if "string" in first.type:  # a docstring or "use client"
        return False
    if suffix == ".rs":
        return first.type in ("call_expression", "assignment_expression", "compound_assignment_expr")
    # A deleted module constant is a NameError at import, which any test sees.
    return not (suffix == ".py" and node.parent.type == "module" and first.type == "assignment")


def _never(node, text, suffix, add) -> None:
    condition = node.child_by_field_name("condition")
    if condition is None:
        return
    if text(condition).startswith("let ") or ";" in text(condition):
        return
    if any(c.type == "constexpr" for c in node.children):
        return
    if text(condition).strip("()") in _BOOLS:
        return
    new = {".py": "False", ".go": "false", ".rs": "false"}.get(suffix)
    # `as boolean` keeps the type-checker from calling the branch dead.
    new = new or ("(false as boolean)" if suffix in (".ts", ".tsx") else "(false)")
    add(condition.start_byte, condition.end_byte, condition.start_point[0], new)
