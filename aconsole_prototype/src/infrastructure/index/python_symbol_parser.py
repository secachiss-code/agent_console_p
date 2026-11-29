"""Extract Python declarations and imports from one parsed module.

``parse_python`` runs :func:`ast.parse` once, walks the tree with a qualname
stack, and returns a language-neutral :class:`ParseResult` for the code index.
Functions, coroutines, and classes become :class:`Symbol` records. Every
``import`` and ``from`` binding becomes an :class:`ImportRef`; relative
imports are resolved against the package that contains ``path``.

Positions follow the index convention: lines are 1-based, UTF-8 byte offsets
are 0-based, and a range is half-open. Python reports AST columns as UTF-8
byte offsets, so an absolute offset is the start byte of the node's line plus
that column. The line table counts ``\\n``, ``\\r\\n``, and ``\\r`` endings.

A syntax error produces one :class:`Diagnostic` and no symbols or imports.
The caller must keep the previous generation: a broken revision never yields
a partial replacement.
"""

from __future__ import annotations

import ast
import copy
from dataclasses import dataclass
from pathlib import PurePosixPath

_SYNTAX_ERROR_KIND = "python_syntax_error"


@dataclass(frozen=True, slots=True)
class Symbol:
    """One function, coroutine, or class declaration."""

    id: str
    path: str
    kind: str
    qualname: str
    signature: str
    start_byte: int
    end_byte: int
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class ImportRef:
    """One imported binding written in the module.

    ``specifier`` is the module text as the language writes it; Python strips
    leading relative dots, while TypeScript keeps the raw specifier. ``level``
    is zero for an absolute import and positive for a relative one. ``name`` is
    the imported member, ``None`` for a side-effect import, and ``"*"`` for a
    namespace or glob import. ``alias`` is the local alias. ``module`` is the
    module after resolving a relative level against the current package.
    ``resolved_path`` is the project-relative module path, when one can be
    derived; the index still confirms it against the file inventory.
    ``type_only`` marks a TypeScript ``import type`` or a type-only specifier.
    """

    specifier: str
    name: str | None
    alias: str | None
    level: int
    module: str | None
    resolved_path: str | None
    start_byte: int
    end_byte: int
    line: int
    type_only: bool = False

    @property
    def is_relative(self) -> bool:
        return self.level > 0


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """A parse failure that keeps the previous index generation in place."""

    path: str
    kind: str
    message: str
    line: int | None
    column: int | None
    end_line: int | None
    end_column: int | None
    start_byte: int | None
    end_byte: int | None


@dataclass(frozen=True, slots=True)
class ParseResult:
    """Symbols, imports, and diagnostics for one source file.

    ``namespaces`` names the namespaces a language declares in this file. It
    is empty for languages whose qualnames do not carry a namespace, such as
    Python. C# uses it to map ``using`` directives to files in the inventory.
    """

    path: str
    symbols: tuple[Symbol, ...]
    imports: tuple[ImportRef, ...]
    diagnostics: tuple[Diagnostic, ...]
    namespaces: tuple[str, ...] = ()

    @property
    def is_valid(self) -> bool:
        """Whether the revision may replace the previous file generation."""
        return not self.diagnostics


def parse_python(path: str, source: str) -> ParseResult:
    """Parse ``source`` as the Python module at project-relative ``path``."""
    try:
        tree = ast.parse(source, filename=path)
    except (SyntaxError, ValueError) as error:
        return ParseResult(
            path=path,
            symbols=(),
            imports=(),
            diagnostics=(_syntax_diagnostic(path, source, error),),
        )

    starts = _line_starts(source)
    symbols: list[Symbol] = []
    imports: list[ImportRef] = []
    _visit(tree, path, starts, (), symbols, imports)
    return ParseResult(
        path=path,
        symbols=tuple(symbols),
        imports=tuple(imports),
        diagnostics=(),
    )


def _visit(
    node: ast.AST,
    path: str,
    starts: list[int],
    qualname: tuple[str, ...],
    symbols: list[Symbol],
    imports: list[ImportRef],
) -> None:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        name = node.name
        declared = ".".join((*qualname, name))
        start_line, end_line, start_byte, end_byte = _span(node, starts)
        kind = _kind(node)
        symbols.append(
            Symbol(
                id=f"{path}::{declared}::{start_byte}",
                path=path,
                kind=kind,
                qualname=declared,
                signature=_signature(node),
                start_byte=start_byte,
                end_byte=end_byte,
                start_line=start_line,
                end_line=end_line,
            )
        )
        for child in node.body:
            _visit(child, path, starts, (*qualname, name), symbols, imports)
        return

    if isinstance(node, ast.Import):
        imports.extend(_absolute_imports(node, starts))
        return

    if isinstance(node, ast.ImportFrom):
        imports.extend(_from_imports(node, path, starts))
        return

    for child in ast.iter_child_nodes(node):
        _visit(child, path, starts, qualname, symbols, imports)


def _kind(node: ast.AST) -> str:
    if isinstance(node, ast.ClassDef):
        return "class"
    if isinstance(node, ast.AsyncFunctionDef):
        return "async_function"
    return "function"


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> str:
    clone = copy.copy(node)
    clone.body = [ast.Expr(value=ast.Constant(value=Ellipsis))]
    clone.decorator_list = []
    header = ast.unparse(clone).rsplit("\n", 1)[0]
    if header.endswith(":"):
        header = header[:-1]
    return header.strip()


def _span(node: ast.stmt, starts: list[int]) -> tuple[int, int, int, int]:
    end_line = node.end_lineno if node.end_lineno is not None else node.lineno
    end_column = node.end_col_offset if node.end_col_offset is not None else 0
    return (
        node.lineno,
        end_line,
        _byte_offset(starts, node.lineno, node.col_offset),
        _byte_offset(starts, end_line, end_column),
    )


def _absolute_imports(node: ast.Import, starts: list[int]) -> list[ImportRef]:
    start_line, _, start_byte, end_byte = _span(node, starts)
    return [
        ImportRef(
            specifier=alias.name,
            name=None,
            alias=alias.asname,
            level=0,
            module=alias.name,
            resolved_path=_module_path(alias.name),
            start_byte=start_byte,
            end_byte=end_byte,
            line=start_line,
        )
        for alias in node.names
    ]


def _from_imports(node: ast.ImportFrom, path: str, starts: list[int]) -> list[ImportRef]:
    start_line, _, start_byte, end_byte = _span(node, starts)
    package = _package_parts(path)
    base = _resolve_base(package, node.level, node.module)
    specifier = node.module or ""
    refs: list[ImportRef] = []
    for alias in node.names:
        if node.level > 0 and node.module is None and alias.name != "*":
            parts = None if base is None else (*base, alias.name)
        else:
            parts = base
        module = ".".join(parts) if parts is not None else None
        refs.append(
            ImportRef(
                specifier=specifier,
                name=alias.name,
                alias=alias.asname,
                level=node.level,
                module=module,
                resolved_path=_module_path(module) if module else None,
                start_byte=start_byte,
                end_byte=end_byte,
                line=start_line,
            )
        )
    return refs


def _resolve_base(
    package: tuple[str, ...], level: int, module: str | None
) -> tuple[str, ...] | None:
    if level == 0:
        return tuple(module.split(".")) if module else ()
    levels_up = level - 1
    if levels_up > len(package):
        return None
    root = package[: len(package) - levels_up] if levels_up else package
    if module:
        return (*root, *module.split("."))
    return root


def _package_parts(path: str) -> tuple[str, ...]:
    return tuple(part for part in PurePosixPath(path).parent.parts if part not in {"", "."})


def _module_path(module: str | None) -> str | None:
    if not module:
        return None
    parts = module.split(".")
    if any(not part or part in {".", ".."} for part in parts):
        return None
    return "/".join(parts) + ".py"


def _line_starts(source: str) -> list[int]:
    """Return the UTF-8 byte offset where each 1-based line starts."""
    starts = [0]
    offset = 0
    index = 0
    length = len(source)
    while index < length:
        character = source[index]
        if character == "\r":
            offset += 1
            if index + 1 < length and source[index + 1] == "\n":
                index += 1
                offset += 1
            starts.append(offset)
        elif character == "\n":
            offset += 1
            starts.append(offset)
        else:
            offset += len(character.encode("utf-8"))
        index += 1
    return starts


def _line_char_starts(source: str) -> list[int]:
    """Return the character index where each 1-based line starts."""
    starts = [0]
    index = 0
    length = len(source)
    while index < length:
        character = source[index]
        if character == "\r":
            if index + 1 < length and source[index + 1] == "\n":
                index += 1
            starts.append(index + 1)
        elif character == "\n":
            starts.append(index + 1)
        index += 1
    return starts


def _byte_offset(starts: list[int], line: int, column: int) -> int:
    if line < 1:
        return 0
    index = line - 1
    if index >= len(starts):
        return starts[-1]
    return starts[index] + column


def _syntax_byte_offset(
    source: str,
    starts: list[int],
    char_starts: list[int],
    line: int,
    column: int,
) -> int | None:
    """Convert a 1-based character column from ``SyntaxError`` to bytes."""
    if line < 1 or column < 1:
        return None
    index = line - 1
    if index >= len(starts) or index >= len(char_starts):
        return None
    first = char_starts[index]
    return starts[index] + len(source[first : first + column - 1].encode("utf-8"))


def _syntax_diagnostic(path: str, source: str, error: SyntaxError | ValueError) -> Diagnostic:
    if isinstance(error, SyntaxError):
        line = error.lineno
        column = error.offset
        end_line = error.end_lineno
        end_column = error.end_offset
        message = error.msg
    else:
        line = None
        column = None
        end_line = None
        end_column = None
        message = str(error)
    starts = _line_starts(source)
    char_starts = _line_char_starts(source)
    start_byte = (
        _syntax_byte_offset(source, starts, char_starts, line, column)
        if line is not None and column is not None
        else None
    )
    end_byte = (
        _syntax_byte_offset(source, starts, char_starts, end_line, end_column)
        if end_line is not None and end_column is not None
        else None
    )
    return Diagnostic(
        path=path,
        kind=_SYNTAX_ERROR_KIND,
        message=message,
        line=line,
        column=column,
        end_line=end_line,
        end_column=end_column,
        start_byte=start_byte,
        end_byte=end_byte,
    )
