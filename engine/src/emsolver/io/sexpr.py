"""Iterative S-expression reader for KiCad files.

Iterative on purpose: real boards nest deeply and Python's recursion limit
must never decide whether a file loads.
"""

from __future__ import annotations

import re

_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)
_ESC = re.compile(r"\\(.)", re.S)
_ESC_MAP = {"n": "\n", "t": "\t", "r": "\r"}


class QStr(str):
    """A string that was quoted in the file (names, values), as opposed to a bare atom."""

    __slots__ = ()


def _unescape(s: str) -> str:
    return _ESC.sub(lambda m: _ESC_MAP.get(m.group(1), m.group(1)), s)


def parse_sexpr(text: str) -> list:
    """Parse one top-level S-expression into nested lists of str / QStr atoms."""
    stack: list[list] = [[]]
    pos, n = 0, len(text)
    while pos < n:
        m = _TOKEN.match(text, pos)
        if m is None:
            if text[pos:].strip() == "":
                break
            raise ValueError(f"unexpected character at offset {pos}")
        pos = m.end()
        if m.group(1):
            new: list = []
            stack[-1].append(new)
            stack.append(new)
        elif m.group(2):
            if len(stack) == 1:
                raise ValueError(f"unbalanced ')' at offset {m.start(2)}")
            stack.pop()
        elif m.group(3) is not None:
            stack[-1].append(QStr(_unescape(m.group(3))))
        elif m.group(4) is not None:
            stack[-1].append(m.group(4))
    if len(stack) != 1:
        raise ValueError(f"unbalanced expression: {len(stack) - 1} unclosed '('")
    top = stack[0]
    if len(top) != 1 or not isinstance(top[0], list):
        raise ValueError("expected exactly one top-level list")
    return top[0]


def find(node: list, key: str) -> list | None:
    """First direct child list whose head atom is `key`, else None."""
    for child in node:
        if isinstance(child, list) and child and child[0] == key:
            return child
    return None


def find_all(node: list, key: str) -> list[list]:
    """All direct child lists whose head atom is `key`."""
    return [c for c in node if isinstance(c, list) and c and c[0] == key]
