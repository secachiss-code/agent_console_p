"""Gradient AST compression for Python context slices.

I08 keeps the target module intact at ``d=0`` and turns adjacent modules into
syntax-valid interface skeletons at ``d=1``. A skeleton is produced with
source-span edits rather than ``ast.unparse`` so imports, decorators,
multiline signatures, annotations, defaults, and docstrings survive unchanged.
Only function bodies are replaced by ``...``.

The compressor walks declarations at module and class level. A function nested
inside another function is implementation detail and is removed together with
its enclosing body; a class nested in a class is still visited exactly once.

A module with a syntax diagnostic has no reliable interface. :func:`compress`
and :func:`render_signatures` raise :class:`InvalidPythonModule` for such a
module at ``d=1`` instead of returning an empty string that could be mistaken
for a successful hit. At ``d=0`` the source is returned verbatim, even when it
is broken, because the target slice is not an interface record.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass, field

from infrastructure.index.python_symbol_parser import (
    Diagnostic,
    ImportRef,
    ParseResult,
    Symbol,
    parse_python,
)

__all__ = [
    "InvalidPythonModule",
    "ParsedPythonModule",
    "compress",
    "render_signatures",
]

type FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


class InvalidPythonModule(ValueError):
    """A module has no trustworthy interface because its AST is invalid."""


@dataclass(frozen=True, slots=True)
class ParsedPythonModule:
    """One Python module together with its syntax tree and parse result.

    Callers normally use :meth:`parse`. Supplying ``parse_result`` or ``tree``
    is optional; the constructor fills whichever value is missing so a module
    can be created from ``path`` and ``source`` alone.
    """

    path: str
    source: str
    parse_result: ParseResult | None = field(
        default=None, repr=False, compare=False
    )
    tree: ast.Module | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        result = self.parse_result
        if result is None:
            result = parse_python(self.path, self.source)
        tree = self.tree
        if tree is None and result.is_valid:
            try:
                tree = ast.parse(self.source, filename=self.path)
            except (SyntaxError, ValueError):
                result = parse_python(self.path, self.source)
        object.__setattr__(self, "parse_result", result)
        object.__setattr__(self, "tree", tree)

    @classmethod
    def parse(cls, path: str, source: str) -> ParsedPythonModule:
        """Parse ``source`` as the module at project-relative ``path``."""
        result = parse_python(path, source)
        tree = ast.parse(source, filename=path) if result.is_valid else None
        return cls(path=path, source=source, parse_result=result, tree=tree)

    @property
    def is_valid(self) -> bool:
        """Whether the module has a trustworthy AST and interface."""
        return (
            self.parse_result is not None
            and self.parse_result.is_valid
            and self.tree is not None
        )

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        """Syntax diagnostics that made the module unusable as an interface."""
        return () if self.parse_result is None else self.parse_result.diagnostics

    @property
    def symbols(self) -> tuple[Symbol, ...]:
        """Parser symbols, kept for callers that already hold an index record."""
        return () if self.parse_result is None else self.parse_result.symbols

    @property
    def imports(self) -> tuple[ImportRef, ...]:
        """Parser import references, kept for callers that build graph edges."""
        return () if self.parse_result is None else self.parse_result.imports


def compress(parsed: ParsedPythonModule, *, target: bool) -> str:
    """Return the full target source or the skeleton of a neighbor module."""
    return render_signatures(parsed, include_bodies=target)


def render_signatures(
    parsed: ParsedPythonModule,
    *,
    include_bodies: bool = False,
) -> str:
    """Render ``parsed`` with function bodies kept or replaced by ``...``.

    ``include_bodies=True`` is the ``d=0`` slice and returns the source
    unchanged. ``include_bodies=False`` is the ``d=1`` slice; a broken AST
    raises :class:`InvalidPythonModule` rather than yielding a false hit.
    """
    if include_bodies:
        return parsed.source
    if not parsed.is_valid or parsed.tree is None:
        raise InvalidPythonModule(_invalid_message(parsed))
    return _render_skeleton(parsed.source, parsed.tree)


def _invalid_message(parsed: ParsedPythonModule) -> str:
    diagnostics = parsed.diagnostics
    if not diagnostics:
        return f"{parsed.path}: no reliable interface"
    first = diagnostics[0]
    return (
        f"{parsed.path}: no reliable interface: "
        f"{first.kind}: {first.message}"
    )


def _render_skeleton(source: str, tree: ast.Module) -> str:
    functions = tuple(_interface_functions(tree))
    if not functions:
        return source

    source_bytes = source.encode("utf-8")
    char_starts, byte_starts = _line_starts(source)
    edits: list[tuple[int, int, str]] = []
    for node in functions:
        edit = _body_edit(
            source,
            source_bytes,
            char_starts,
            byte_starts,
            node,
        )
        if edit is not None:
            edits.append(edit)

    result = source
    for start, end, replacement in sorted(edits, key=lambda item: item[0], reverse=True):
        result = result[:start] + replacement + result[end:]
    return result


def _interface_functions(tree: ast.Module) -> Iterator[FunctionNode]:
    """Yield module-level and class-level functions without entering bodies."""
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        for child in reversed(tuple(ast.iter_child_nodes(node))):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield child
            elif isinstance(child, ast.Lambda):
                continue
            else:
                stack.append(child)


def _body_edit(
    source: str,
    source_bytes: bytes,
    char_starts: list[int],
    byte_starts: list[int],
    node: FunctionNode,
) -> tuple[int, int, str] | None:
    body = node.body
    if not body:
        return None

    docstring = _docstring_statement(node)
    docstring_index = 1 if docstring is not None else 0
    if docstring is not None and docstring_index == len(body):
        end = _char_offset(
            source_bytes,
            char_starts,
            byte_starts,
            docstring.end_lineno or docstring.lineno,
            docstring.end_col_offset or 0,
        )
        prefix = _indent_before(
            source,
            source_bytes,
            char_starts,
            byte_starts,
            docstring.lineno,
            docstring.col_offset,
        )
        if prefix.strip():
            return end, end, "; ..."
        return end, end, "\n" + prefix + "..."

    first = body[docstring_index]
    last = body[-1]
    start = _char_offset(
        source_bytes,
        char_starts,
        byte_starts,
        first.lineno,
        first.col_offset,
    )
    end = _char_offset(
        source_bytes,
        char_starts,
        byte_starts,
        last.end_lineno or last.lineno,
        last.end_col_offset or 0,
    )
    end = max(
        end,
        _line_content_end(
            source,
            char_starts,
            last.end_lineno or last.lineno,
        ),
    )
    return start, end, "..."


def _docstring_statement(node: FunctionNode) -> ast.Expr | None:
    if not node.body:
        return None
    first = node.body[0]
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    ):
        return first
    return None


def _indent_before(
    source: str,
    source_bytes: bytes,
    char_starts: list[int],
    byte_starts: list[int],
    line: int,
    byte_column: int,
) -> str:
    index = min(max(line - 1, 0), len(char_starts) - 1)
    line_start = char_starts[index]
    column = _char_offset(
        source_bytes,
        char_starts,
        byte_starts,
        line,
        byte_column,
    )
    return source[line_start:column]


def _char_offset(
    source_bytes: bytes,
    char_starts: list[int],
    byte_starts: list[int],
    line: int,
    byte_column: int,
) -> int:
    index = min(max(line - 1, 0), len(char_starts) - 1)
    start = byte_starts[index]
    prefix = source_bytes[start : start + byte_column]
    return char_starts[index] + len(prefix.decode("utf-8"))


def _line_content_end(
    source: str,
    char_starts: list[int],
    line: int,
) -> int:
    """Return the character offset just after the line's content."""
    index = min(max(line - 1, 0), len(char_starts) - 1)
    start = char_starts[index]
    end = char_starts[index + 1] if index + 1 < len(char_starts) else len(source)
    line_text = source[start:end]
    if line_text.endswith("\r\n"):
        return end - 2
    if line_text.endswith(("\n", "\r")):
        return end - 1
    return end


def _line_starts(source: str) -> tuple[list[int], list[int]]:
    """Return the character and UTF-8 byte offset of every line start."""
    char_starts = [0]
    byte_starts = [0]
    char_offset = 0
    byte_offset = 0
    for line in source.splitlines(keepends=True):
        char_offset += len(line)
        byte_offset += len(line.encode("utf-8"))
        char_starts.append(char_offset)
        byte_starts.append(byte_offset)
    return char_starts, byte_starts
