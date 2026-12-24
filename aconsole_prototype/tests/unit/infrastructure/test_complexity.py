"""Worked examples of cyclomatic complexity per language: 1 + branch points."""

from __future__ import annotations

from infrastructure.index.file_metrics import file_metrics
from infrastructure.index.language_detect import detect_language

_PY = b"""
def parse(a, b, items):
    if a and b or a:
        for x in items:
            pass
    elif b:
        pass
    while a:
        break
    try:
        pass
    except ValueError:
        pass
    z = 1 if a else 2
    v = [x for x in items if x]
    match a:
        case 1:
            pass
        case _:
            pass
    def inner():
        return 1 if a else 0
    return lambda: a or b

class Reader:
    def read(self):
        return 1
"""

_TS = b"""
function f(a, b) { if (a && b || c ?? d) { for (const x of y) {} } else if (b) {}
  while (a) {} do {} while (b);
  switch (a) { case 1: break; default: }
  try {} catch (e) {} const z = a ? 1 : 2; const g = () => (a ? 1 : 2); }
class K { m() { for (let i = 0; i < 1; i++) {} } }
"""

_RS = b"""
fn f(a: bool) -> i32 { if a && b || c { } else if b {} while a {} loop {} for x in y {}
  match a { 1 => 2, _ => 3 } let c = |x| if x { 1 } else { 2 }; 0 }
#[cfg(test)] mod tests { #[test] fn t() {} }
"""

_CS = b"""
class K { int M(int a) { if (a > 1 && b || c ?? d) {} else if (b) {} for (;;) {}
  foreach (var x in y) {} while (a) {} do {} while (b);
  switch (a) { case 1: break; default: break; } try {} catch (E e) {}
  var z = a ? 1 : 2; var w = a switch { 1 => 2, _ => 3 }; return 0; }
  int P { get { return a ? 1 : 0; } } }
"""


def _table(path: str, source: bytes) -> dict[str, tuple[int, dict[str, int]]]:
    found = file_metrics(path, source)
    assert found.status == "ok"
    return {item.qualname: (item.complexity, item.parts()) for item in found.functions}


def test_python() -> None:
    table = _table("a.py", _PY)
    # 1 + if, elif, comprehension if + for, while, for (loops 3) + except + match case 1
    # + ternary + and/or (2) + lambda's or (1).
    assert table["parse"] == (13, {"base": 1, "condition": 3, "boolean": 3, "loop": 3,
                                   "except": 1, "ternary": 1, "case": 1})
    assert table["parse.inner"] == (2, {"base": 1, "ternary": 1})
    assert table["Reader.read"] == (1, {"base": 1})


def test_typescript() -> None:
    table = _table("a.ts", _TS)
    assert table["f"] == (12, {"base": 1, "condition": 2, "boolean": 3, "loop": 3, "case": 1,
                               "except": 1, "ternary": 1})
    assert table["f.g"] == (2, {"base": 1, "ternary": 1})
    assert table["K.m"][0] == 2


def test_rust_with_inline_tests() -> None:
    found = file_metrics("a.rs", _RS)
    table = {item.qualname: item for item in found.functions}
    # if, else if, the closure's if (3) + && || + three loops + one non-default arm.
    assert table["f"].complexity == 10
    assert table["tests.t"].test and not table["f"].test
    assert found.inline_tests == 1


def test_csharp() -> None:
    table = _table("a.cs", _CS)
    assert table["K.M"][0] == 14
    assert table["K.P.get"] == (2, {"base": 1, "ternary": 1})


def test_unsupported_and_broken() -> None:
    assert file_metrics("a.go", b"package a").status == "unsupported"
    assert file_metrics("a.py", b"def (:").status == "syntax_error"


def test_language_sources() -> None:
    assert detect_language("a/b.py").source == "extension"
    assert detect_language("Dockerfile").value == "dockerfile"
    found = detect_language("bin/run", b"#!/usr/bin/env python3\nprint(1)\n")
    assert (found.value, found.source) == ("python", "shebang")
    assert detect_language("bin/tool", b"#!/bin/bash\n").value == "shell"
    assert detect_language("bin/blob", b"\x7fELF").value == ""
