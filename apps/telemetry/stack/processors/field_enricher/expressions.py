"""Derived-field expressions: a small subset of Python, built once at load.

Do not replace this with eval(). An expression in eval() can reach every object
in the process, also when the builtins are empty. Here, a syntax node that is
not in `_build` is refused when the file loads. To allow more, add one entry
and one test.
"""

import ast
import logging
import math
import operator

_FUNCTIONS = {"abs": abs, "len": len, "max": max, "min": min, "math.sqrt": math.sqrt}
_ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_COMPARISONS = {ast.Lt: operator.lt, ast.Gt: operator.gt, ast.GtE: operator.ge, ast.IsNot: operator.is_not}


def _number(value):
    """Return an operand that cannot fill the memory.

    A list times a number repeats the list. An int above 1024 bits is out of
    the range of a float, and more products can make it grow without limit.
    """
    if isinstance(value, float) or (isinstance(value, int) and value.bit_length() <= 1024):
        return value
    raise TypeError("operand is not a number, or is too large")


def _build(node):
    """Return a function that maps the message values to the value of `node`."""
    match node:
        case ast.Constant(value=value) if type(value) in (int, float, type(None)):
            return lambda ns: value
        case ast.Name(id=name) if not name.startswith("_"):
            return lambda ns: ns[name]
        case ast.Subscript(value=ast.Name() as base, slice=ast.Constant(value=int(index))):
            items = _build(base)
            return lambda ns: items(ns)[index]
        case ast.BinOp(left=left, op=ast.Pow(), right=ast.Constant(value=2)):
            base = _build(left)
            return lambda ns: _number(base(ns)) ** 2
        case ast.BinOp(left=left, op=op, right=right) if type(op) in _ARITHMETIC:
            calc, a, b = _ARITHMETIC[type(op)], _build(left), _build(right)
            return lambda ns: calc(_number(a(ns)), _number(b(ns)))
        case ast.Compare(left=left, ops=[op], comparators=[right]) if type(op) in _COMPARISONS:
            compare, a, b = _COMPARISONS[type(op)], _build(left), _build(right)
            return lambda ns: compare(a(ns), b(ns))
        case ast.BoolOp(op=ast.And(), values=[left, right]):
            a, b = _build(left), _build(right)
            return lambda ns: a(ns) and b(ns)
        case ast.IfExp(test=test, body=body, orelse=orelse):
            condition, a, b = _build(test), _build(body), _build(orelse)
            return lambda ns: a(ns) if condition(ns) else b(ns)
        case ast.Call(func=func, args=[arg], keywords=[]) if ast.unparse(func) in _FUNCTIONS:
            function, a = _FUNCTIONS[ast.unparse(func)], _build(arg)
            return lambda ns: function(a(ns))
    raise ValueError(f"{ast.unparse(node)!r} is not allowed")


def compile_fields(fields):
    """Return (name, function) for each `name` and `expr`. Raise ValueError if one is not allowed."""
    compiled = []
    for field in fields:
        try:
            compiled.append((field["name"], _build(ast.parse(field["expr"].strip(), mode="eval").body)))
        except Exception as e:
            raise ValueError(f"derived field {field!r}: {e}") from e
    return compiled


def enrich(msg, fields):
    """Return the message plus its derived fields. A field that fails for this message is left out."""
    out = dict(msg)
    ns = {k: v for k, v in msg.items() if isinstance(v, (int, float, list, type(None)))}
    for name, function in fields:
        try:
            out[name] = ns[name] = function(ns)
        except Exception as e:  # noqa: BLE001 a missing signal must not stop the other fields
            logging.debug("Field '%s' eval error: %s", name, e)
    return out
