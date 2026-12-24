"""Cyclomatic complexity of TypeScript, Rust and C# functions on tree-sitter trees.

The rule is the one of ``python_complexity``: 1 per function plus each condition,
loop, case other than the default one, ``catch``, conditional expression and
``&&``/``||``/``??`` operand. Closures stay part of their function; other nested
functions are measured on their own. Rust ``#[test]`` functions and everything
inside a ``#[cfg(test)]`` block are marked as tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import tree_sitter_c_sharp
import tree_sitter_rust
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from domain.analysis.code_facts_dto import BranchPoint, FileMetrics, FunctionMetric
from infrastructure.index.tree_complexity_grammars import GRAMMARS, Grammar
from infrastructure.index.tree_sitter_gate import parse_lock

_LANGUAGES = {
    "typescript": Language(tree_sitter_typescript.language_typescript()),
    "tsx": Language(tree_sitter_typescript.language_tsx()),
    "rust": Language(tree_sitter_rust.language()),
    "csharp": Language(tree_sitter_c_sharp.language()),
}


@dataclass
class _Walk:
    grammar: Grammar
    found: list[FunctionMetric] = field(default_factory=list)


def tree_metrics(kind: str, source: bytes) -> FileMetrics:
    """``kind``: ``typescript``, ``tsx``, ``rust`` or ``csharp``."""
    grammar = GRAMMARS["typescript" if kind == "tsx" else kind]
    with parse_lock:
        root = Parser(_LANGUAGES[kind]).parse(source).root_node
        if root.has_error:
            return FileMetrics("syntax_error")
        walk = _Walk(grammar)
        _scope(walk, root, (), test=False)
    found = tuple(walk.found)
    return FileMetrics("ok", found, sum(item.test for item in found))


def _scope(walk: _Walk, node: Node, prefix: tuple[str, ...], *, test: bool) -> None:
    grammar = walk.grammar
    for child in node.named_children:
        if child.type in grammar.functions:
            _function(walk, child, prefix, test=test)
        elif child.type in grammar.scopes:
            name = _text(child.child_by_field_name(grammar.scopes[child.type]))
            _scope(walk, child, (*prefix, name) if name else prefix,
                   test=test or _marked(child, "cfg(test)"))
        else:
            _scope(walk, child, prefix, test=test)


def _function(walk: _Walk, node: Node, prefix: tuple[str, ...], *, test: bool) -> None:
    name = _name(node) or f"(анонимная, строка {node.start_point[0] + 1})"
    points: list[BranchPoint] = []
    nested: list[Node] = []
    body = node.child_by_field_name("body")
    for child in (body,) if body is not None else node.named_children:
        _points(walk.grammar, child, points, nested)
    qualname = (*prefix, name)
    walk.found.append(FunctionMetric(
        ".".join(qualname), name, node.start_point[0] + 1, node.end_point[0] + 1,
        tuple(points), test or _marked(node, "test")))
    for inner in nested:
        if inner.type in walk.grammar.functions:
            _function(walk, inner, qualname, test=test)
        else:
            _scope(walk, inner, qualname, test=test)


def _points(grammar: Grammar, node: Node, points: list[BranchPoint], nested: list[Node]) -> None:
    if node.type in grammar.functions or node.type in grammar.scopes:
        nested.append(node)
        return
    kind = grammar.points.get(node.type)
    if kind is not None and not _catch_all(node):
        points.append(BranchPoint(kind, node.start_point[0] + 1))
    if node.type == "binary_expression":
        operator = node.child_by_field_name("operator")
        if operator is not None and operator.type in ("&&", "||", "??"):
            points.append(BranchPoint("boolean", operator.start_point[0] + 1))
    for child in node.named_children:
        _points(grammar, child, points, nested)


def _catch_all(node: Node) -> bool:
    """``_ =>`` and ``default:`` add no path of their own."""
    if node.type in ("match_arm", "switch_expression_arm"):
        pattern = node.child_by_field_name("pattern") or node.named_child(0)
        return _text(pattern).strip() in ("_", "")
    if node.type == "switch_section":
        return _text(node).lstrip().startswith("default")
    return False


def _name(node: Node) -> str:
    parent = node.parent
    if parent is not None and parent.type == "accessor_list" and parent.parent is not None:
        keyword = _text(node).lstrip().split("{")[0].split("=>")[0].split()
        owner = _text(parent.parent.child_by_field_name("name"))
        return f"{owner}.{keyword[-1] if keyword else ''}"
    own = node.child_by_field_name("name")
    if own is not None:
        return _text(own)
    while parent is not None and parent.type in ("parenthesized_expression", "as_expression"):
        parent = parent.parent
    if parent is None:
        return ""
    target = parent.child_by_field_name("name") or parent.child_by_field_name("key") \
        or parent.child_by_field_name("left")
    return _text(target) if parent.type in (
        "variable_declarator", "pair", "assignment_expression", "public_field_definition",
        "property_signature") else ""


def _marked(node: Node, attribute: str) -> bool:
    """A Rust item is marked by the ``#[...]`` siblings right before it."""
    sibling = node.prev_named_sibling
    while sibling is not None and sibling.type == "attribute_item":
        if attribute in _text(sibling).replace(" ", ""):
            return True
        sibling = sibling.prev_named_sibling
    return False


def _text(node: Node | None) -> str:
    return "" if node is None or node.text is None else node.text.decode("utf-8", "replace")
