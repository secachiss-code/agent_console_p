"""Cyclomatic complexity of every Python function, measured on the AST.

1 for the function, plus one for each ``if``/``elif``, conditional expression,
loop (``for``, ``while``, comprehension ``for``), comprehension ``if``,
``except`` handler, ``case`` other than the catch-all ``case _``, and each extra
operand of ``and``/``or``. A nested function or class body is measured on its own;
a ``lambda`` stays part of the function that holds it.
"""

from __future__ import annotations

import ast

from domain.analysis.code_facts_dto import BranchPoint, FileMetrics, FunctionMetric

type _Function = ast.FunctionDef | ast.AsyncFunctionDef


def python_metrics(source: str) -> FileMetrics:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return FileMetrics("syntax_error")
    found: list[FunctionMetric] = []
    _scope(tree, (), found)
    return FileMetrics("ok", tuple(found))


def _scope(node: ast.AST, prefix: tuple[str, ...], found: list[FunctionMetric]) -> None:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
            _function(child, prefix, found)
        elif isinstance(child, ast.ClassDef):
            _scope(child, (*prefix, child.name), found)
        else:
            _scope(child, prefix, found)


def _function(node: _Function, prefix: tuple[str, ...], found: list[FunctionMetric]) -> None:
    points: list[BranchPoint] = []
    nested: list[ast.AST] = []
    for statement in node.body:
        _points(statement, points, nested)
    qualname = (*prefix, node.name)
    found.append(FunctionMetric(".".join(qualname), node.name, node.lineno,
                                node.end_lineno or node.lineno, tuple(points)))
    for inner in nested:
        if isinstance(inner, ast.FunctionDef | ast.AsyncFunctionDef):
            _function(inner, qualname, found)
        elif isinstance(inner, ast.ClassDef):
            _scope(inner, (*qualname, inner.name), found)


def _points(node: ast.AST, points: list[BranchPoint], nested: list[ast.AST]) -> None:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        nested.append(node)
        return
    kind = _kind(node)
    if kind is not None:
        line = node.pattern.lineno if isinstance(node, ast.match_case) else getattr(
            node, "lineno", 0)
        points.append(BranchPoint(kind, line))
    if isinstance(node, ast.BoolOp):
        points.extend(BranchPoint("boolean", value.lineno) for value in node.values[1:])
    if isinstance(node, ast.comprehension):
        line = node.target.lineno
        points.append(BranchPoint("loop", line))
        points.extend(BranchPoint("condition", test.lineno) for test in node.ifs)
    for child in ast.iter_child_nodes(node):
        _points(child, points, nested)


def _kind(node: ast.AST) -> str | None:
    match node:
        case ast.If():
            return "condition"
        case ast.IfExp():
            return "ternary"
        case ast.For() | ast.AsyncFor() | ast.While():
            return "loop"
        case ast.ExceptHandler():
            return "except"
        case ast.match_case(pattern=ast.MatchAs(pattern=None, name=None)):
            return None
        case ast.match_case():
            return "case"
        case _:
            return None
