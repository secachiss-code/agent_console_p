"""Extract TypeScript declarations and module references from one syntax tree.

``parse_typescript`` builds one tree-sitter parse tree and walks declarations:
functions, classes, interfaces, methods, type aliases, and enums. A symbol
qualname carries every enclosing namespace, class, or interface, so two methods
with the same name in different types stay distinct.

Static ``import`` statements, ``export ... from`` statements, and a dynamic
``import()`` whose argument is a string literal become :class:`ImportRef`
records. ``import type`` and type-only specifiers are marked ``type_only``; a
re-export keeps the exported name and alias without turning it into a local
symbol. A dynamic import whose argument is an expression is not guessed and
produces no reference.

Module text stays the raw specifier. :func:`resolve_local_imports` maps a
relative specifier or a tsconfig ``paths`` alias to a file only when that file
is present in the supplied inventory; an unknown package or alias never
becomes a fabricated local path.

Positions follow the index convention: lines are 1-based, UTF-8 byte offsets
are 0-based, and a range is half-open. Tree-sitter reports byte offsets, so a
declaration range is copied from its node. A tree with any error returns one
diagnostic and no symbols or imports, which keeps the previous index
generation in place.
"""

from __future__ import annotations

import json
import posixpath
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import cast, final

import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from infrastructure.index.python_symbol_parser import (
    Diagnostic,
    ImportRef,
    ParseResult,
    Symbol,
)
from infrastructure.index.tree_sitter_gate import parse_lock

_SYNTAX_ERROR_KIND = "typescript_syntax_error"

_LANGUAGE = Language(tree_sitter_typescript.language_typescript())
_TSX_LANGUAGE = Language(tree_sitter_typescript.language_tsx())

_SYMBOL_KINDS: dict[str, str] = {
    "function_declaration": "function",
    "function_signature": "function",
    "generator_function_declaration": "function",
    "function_expression": "function",
    "class_declaration": "class",
    "abstract_class_declaration": "class",
    "class": "class",
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "enum_declaration": "enum",
    "method_definition": "method",
    "method_signature": "method",
    "abstract_method_signature": "method",
}

_METHOD_KINDS: frozenset[str] = frozenset(
    {"method_definition", "method_signature", "abstract_method_signature"}
)

_STATEMENT_CONTAINERS: frozenset[str] = frozenset(
    {
        "program",
        "statement_block",
        "if_statement",
        "else_clause",
        "for_statement",
        "for_in_statement",
        "while_statement",
        "do_statement",
        "try_statement",
        "catch_clause",
        "finally_clause",
        "switch_statement",
        "switch_case",
        "switch_default",
        "labeled_statement",
        "with_statement",
        "class_static_block",
    }
)

_SOURCE_SUFFIXES: tuple[str, ...] = (".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mjs", ".cjs")
_SCRIPT_SUFFIXES: frozenset[str] = frozenset({".js", ".jsx", ".mjs", ".cjs"})
_PROBE_EXTENSIONS: tuple[str, ...] = (".ts", ".tsx", ".d.ts")
_INDEX_FILES: tuple[str, ...] = (
    "index.ts",
    "index.tsx",
    "index.d.ts",
    "index.js",
    "index.jsx",
)


@dataclass(frozen=True, slots=True)
class TsConfig:
    """The ``compilerOptions`` subset needed to resolve a local alias.

    ``base_url`` is a project-relative directory. ``paths`` maps a tsconfig
    pattern such as ``@lib/*`` to one or more targets such as ``src/*``.
    """

    base_url: str = "."
    paths: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])

    @classmethod
    def from_document(cls, document: Mapping[str, object], *, directory: str = ".") -> TsConfig:
        """Build a config from parsed tsconfig JSON.

        A full document with ``compilerOptions`` and a bare compiler-options
        mapping are both accepted. ``directory`` is the project-relative
        directory that contains the tsconfig file.
        """
        nested = document.get("compilerOptions")
        options = (
            cast("Mapping[str, object]", nested)
            if isinstance(nested, Mapping)
            else document
        )
        base = options.get("baseUrl")
        base_url = _join_path(directory, base) if isinstance(base, str) else _normalize(directory)
        raw_paths = options.get("paths")
        paths: dict[str, tuple[str, ...]] = {}
        if isinstance(raw_paths, Mapping):
            for pattern, targets in cast("Mapping[str, object]", raw_paths).items():
                values = _targets(targets)
                if values:
                    paths[pattern] = values
        return cls(base_url=base_url, paths=paths)


def parse_typescript(
    path: str,
    source: bytes,
    *,
    inventory: Iterable[str] | None = None,
    tsconfig: TsConfig | Mapping[str, object] | None = None,
) -> ParseResult:
    """Parse ``source`` as the TypeScript file at project-relative ``path``.

    ``inventory`` lists project-relative files that exist. When it is given,
    relative specifiers and tsconfig aliases whose target is in the inventory
    receive ``resolved_path``. Without an inventory every reference keeps its
    raw specifier and no local path is guessed.
    """
    language = _TSX_LANGUAGE if PurePosixPath(path).suffix == ".tsx" else _LANGUAGE
    with parse_lock:
        tree = Parser(language).parse(source)
        root = tree.root_node
        if root.has_error:
            return ParseResult(
                path=path,
                symbols=(),
                imports=(),
                diagnostics=(_syntax_diagnostic(path, source, root),),
            )

        collector = _Collector(path, source)
        result = collector.collect(root)
        if inventory is None:
            return result
        config = _coerce_config(tsconfig)
        known = frozenset(inventory)
        imports = tuple(
            replace(ref, resolved_path=_resolve_specifier(path, ref.specifier, known, config))
            for ref in result.imports
        )
        return replace(result, imports=imports)


def resolve_local_imports(
    records: Mapping[str, ParseResult],
    *,
    inventory: Iterable[str] | None = None,
    tsconfig: TsConfig | Mapping[str, object] | None = None,
) -> dict[str, ParseResult]:
    """Return ``records`` with local TypeScript module references resolved.

    The default inventory is the set of paths in ``records`` itself. A
    specifier resolves only to a path that the inventory confirms, so an
    external package, a missing file, or an unmatched tsconfig alias stays
    unresolved.
    """
    known = frozenset(inventory) if inventory is not None else frozenset(records)
    config = _coerce_config(tsconfig)
    resolved: dict[str, ParseResult] = {}
    for path, record in records.items():
        if not record.is_valid:
            resolved[path] = record
            continue
        imports = tuple(
            replace(ref, resolved_path=_resolve_specifier(path, ref.specifier, known, config))
            for ref in record.imports
        )
        resolved[path] = replace(record, imports=imports)
    return resolved


def load_tsconfig(
    path: Path,
    *,
    project_root: Path | None = None,
) -> TsConfig | None:
    """Read ``path`` as tsconfig JSON and return its local alias settings.

    A missing file, invalid JSON, or a non-object document returns ``None``.
    When ``project_root`` is given, a path inside it is stored relative to that
    root; otherwise ``baseUrl`` is interpreted from the file's parent text.
    """
    try:
        document = cast("object", json.loads(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(document, Mapping):
        return None
    directory = "."
    if project_root is not None:
        try:
            directory = path.resolve().parent.relative_to(project_root.resolve()).as_posix()
        except (OSError, ValueError):
            return None
    return TsConfig.from_document(
        cast("Mapping[str, object]", document),
        directory=directory,
    )


@final
class _Collector:
    """Mutable walk state for one parsed TypeScript file."""

    def __init__(self, path: str, source: bytes) -> None:
        self.path = path
        self.source = source
        self.symbols: list[Symbol] = []
        self.imports: list[ImportRef] = []

    def collect(self, root: Node) -> ParseResult:
        self._visit_statement(root, ())
        self._collect_dynamic_imports(root)
        self.imports.sort(key=lambda ref: (ref.start_byte, ref.end_byte))
        return ParseResult(
            path=self.path,
            symbols=tuple(self.symbols),
            imports=tuple(self.imports),
            diagnostics=(),
        )

    def _visit_statement(self, node: Node, scope: tuple[str, ...]) -> None:
        kind = node.type
        if kind == "import_statement":
            self._add_import(node)
            return
        if kind == "export_statement":
            self._visit_export(node, scope)
            return
        if kind == "ambient_declaration":
            self._visit_ambient(node, scope)
            return
        if kind == "internal_module":
            self._visit_namespace(node, scope)
            return
        if kind in _SYMBOL_KINDS:
            self._visit_declaration(node, scope, None, default_name=None)
            return
        if kind in _STATEMENT_CONTAINERS:
            for child in node.named_children:
                self._visit_statement(child, scope)

    def _visit_export(self, node: Node, scope: tuple[str, ...]) -> None:
        source_node = node.child_by_field_name("source")
        if source_node is not None:
            self._add_reexport(node, source_node)
        default_name = "default" if _has_token(node, "default") else None
        for field_name in ("declaration", "value"):
            child = node.child_by_field_name(field_name)
            if child is not None:
                self._visit_declaration(child, scope, node, default_name=default_name)

    def _visit_ambient(self, node: Node, scope: tuple[str, ...]) -> None:
        for child in node.named_children:
            if child.type in _SYMBOL_KINDS:
                self._visit_declaration(child, scope, node, default_name=None)
                return

    def _visit_namespace(self, node: Node, scope: tuple[str, ...]) -> None:
        name_node = node.child_by_field_name("name")
        name = _node_text(self.source, name_node).strip()
        if not name:
            return
        declared = (*scope, name)
        body = node.child_by_field_name("body")
        if body is None:
            body = next(
                (child for child in node.named_children if child.type == "statement_block"),
                None,
            )
        if body is not None:
            for child in body.named_children:
                self._visit_statement(child, declared)

    def _visit_declaration(
        self,
        node: Node,
        scope: tuple[str, ...],
        outer: Node | None,
        *,
        default_name: str | None,
    ) -> None:
        kind = _SYMBOL_KINDS.get(node.type)
        if kind is None:
            return
        name = _declaration_name(node, self.source, default_name)
        if not name:
            return
        declared = (*scope, name)
        span = outer if outer is not None else node
        self._append_symbol(node, span, kind, declared)
        if kind == "class":
            body = node.child_by_field_name("body")
            if body is not None:
                self._visit_class_body(body, declared)
            return
        if kind == "interface":
            body = node.child_by_field_name("body")
            if body is not None:
                self._visit_interface_body(body, declared)
            return
        body = node.child_by_field_name("body")
        if body is not None:
            for child in body.named_children:
                self._visit_statement(child, declared)

    def _visit_class_body(self, body: Node, scope: tuple[str, ...]) -> None:
        for child in body.named_children:
            if child.type in _METHOD_KINDS:
                self._visit_declaration(child, scope, None, default_name=None)
            elif child.type == "class_static_block":
                self._visit_statement(child, scope)

    def _visit_interface_body(self, body: Node, scope: tuple[str, ...]) -> None:
        for child in body.named_children:
            if child.type in _METHOD_KINDS:
                self._visit_declaration(child, scope, None, default_name=None)

    def _append_symbol(
        self,
        node: Node,
        span: Node,
        kind: str,
        declared: tuple[str, ...],
    ) -> None:
        qualname = ".".join(declared)
        body = node.child_by_field_name("body")
        self.symbols.append(
            Symbol(
                id=f"{self.path}::{qualname}::{span.start_byte}",
                path=self.path,
                kind=kind,
                qualname=qualname,
                signature=_signature(self.source, span, body),
                start_byte=span.start_byte,
                end_byte=span.end_byte,
                start_line=span.start_point.row + 1,
                end_line=span.end_point.row + 1,
            )
        )

    def _add_import(self, node: Node) -> None:
        source_node = node.child_by_field_name("source")
        specifier = _literal_value(self.source, source_node)
        if specifier is None:
            return
        statement_type_only = _has_token(node, "type")
        clause = next(
            (child for child in node.named_children if child.type == "import_clause"),
            None,
        )
        if clause is None:
            self.imports.append(
                _import_ref(node, specifier, name=None, alias=None, type_only=statement_type_only)
            )
            return
        for child in clause.named_children:
            if child.type == "identifier":
                self.imports.append(
                    _import_ref(
                        node,
                        specifier,
                        name="default",
                        alias=_node_text(self.source, child).strip(),
                        type_only=statement_type_only,
                    )
                )
            elif child.type == "namespace_import":
                alias = next(
                    (part for part in child.named_children if part.type == "identifier"),
                    None,
                )
                self.imports.append(
                    _import_ref(
                        node,
                        specifier,
                        name="*",
                        alias=_node_text(self.source, alias).strip() or None,
                        type_only=statement_type_only,
                    )
                )
            elif child.type == "named_imports":
                for specifier_node in child.named_children:
                    if specifier_node.type == "import_specifier":
                        self._add_import_specifier(
                            node,
                            specifier_node,
                            specifier,
                            statement_type_only,
                        )

    def _add_import_specifier(
        self,
        statement: Node,
        node: Node,
        specifier: str,
        statement_type_only: bool,
    ) -> None:
        name = _node_text(self.source, node.child_by_field_name("name")).strip()
        if not name:
            return
        alias = _node_text(self.source, node.child_by_field_name("alias")).strip() or None
        type_only = statement_type_only or _has_token(node, "type")
        self.imports.append(
            _import_ref(
                statement,
                specifier,
                name=_identifier_text(name),
                alias=_identifier_text(alias) if alias is not None else None,
                type_only=type_only,
            )
        )

    def _add_reexport(self, node: Node, source_node: Node) -> None:
        specifier = _literal_value(self.source, source_node)
        if specifier is None:
            return
        statement_type_only = _has_token(node, "type")
        clause = next(
            (child for child in node.named_children if child.type == "export_clause"),
            None,
        )
        if clause is not None:
            for specifier_node in clause.named_children:
                if specifier_node.type != "export_specifier":
                    continue
                name = _node_text(self.source, specifier_node.child_by_field_name("name"))
                if not name.strip():
                    continue
                alias = _node_text(self.source, specifier_node.child_by_field_name("alias"))
                type_only = statement_type_only or _has_token(specifier_node, "type")
                self.imports.append(
                    _import_ref(
                        node,
                        specifier,
                        name=_identifier_text(name.strip()),
                        alias=_identifier_text(alias.strip()) if alias.strip() else None,
                        type_only=type_only,
                    )
                )
            return
        namespace = next(
            (child for child in node.named_children if child.type == "namespace_export"),
            None,
        )
        alias = None
        if namespace is not None:
            alias_node = next(
                (part for part in namespace.named_children if part.type == "identifier"),
                None,
            )
            alias = _node_text(self.source, alias_node).strip() or None
        self.imports.append(
            _import_ref(
                node,
                specifier,
                name="*",
                alias=alias,
                type_only=statement_type_only,
            )
        )

    def _collect_dynamic_imports(self, node: Node) -> None:
        if node.type == "call_expression" and _is_dynamic_import(node):
            arguments = next(
                (child for child in node.named_children if child.type == "arguments"),
                None,
            )
            if arguments is not None:
                first = arguments.named_children[0] if arguments.named_children else None
                specifier = _literal_value(self.source, first)
                if specifier is not None:
                    self.imports.append(
                        _import_ref(node, specifier, name=None, alias=None, type_only=False)
                    )
        for child in node.named_children:
            self._collect_dynamic_imports(child)


def _declaration_name(node: Node, source: bytes, default_name: str | None) -> str:
    name = _node_text(source, node.child_by_field_name("name")).strip()
    if not name and node.type in {"function_expression", "class"}:
        return default_name or "default"
    return _identifier_text(name)


def _identifier_text(text: str) -> str:
    if len(text) >= 2 and text[0] in "\"'" and text[-1] == text[0]:
        return text[1:-1]
    return text


def _import_ref(
    node: Node,
    specifier: str,
    *,
    name: str | None,
    alias: str | None,
    type_only: bool,
) -> ImportRef:
    return ImportRef(
        specifier=specifier,
        name=name,
        alias=alias,
        level=_relative_level(specifier),
        module=specifier or None,
        resolved_path=None,
        start_byte=node.start_byte,
        end_byte=node.end_byte,
        line=node.start_point.row + 1,
        type_only=type_only,
    )


def _relative_level(specifier: str) -> int:
    if specifier.startswith("./"):
        return 1
    if specifier.startswith("../"):
        depth = 0
        rest = specifier
        while rest.startswith("../"):
            depth += 1
            rest = rest[3:]
        return depth + 1
    if specifier in {".", ".."}:
        return 1 if specifier == "." else 2
    return 0


def _literal_value(source: bytes, node: Node | None) -> str | None:
    if node is None:
        return None
    kind = node.type
    if kind == "string":
        text = _node_text(source, node)
        if len(text) >= 2 and text[0] in "\"'" and text[-1] == text[0]:
            return _identifier_text(text)
        return None
    if kind == "template_string":
        if any(child.type == "template_substitution" for child in node.named_children):
            return None
        text = _node_text(source, node)
        if len(text) >= 2 and text[0] == "`" and text[-1] == "`":
            return text[1:-1]
    return None


def _is_dynamic_import(node: Node) -> bool:
    function = node.child_by_field_name("function")
    if function is None:
        function = node.named_children[0] if node.named_children else None
    return function is not None and function.type == "import"


def _has_token(node: Node, token: str) -> bool:
    return any(child.type == token for child in node.children)


def _signature(source: bytes, span: Node, body: Node | None) -> str:
    end = body.start_byte if body is not None else span.end_byte
    text = source[span.start_byte:end].decode("utf-8", "replace").rstrip()
    while text.endswith(";"):
        text = text[:-1].rstrip()
    return text.strip()


def _node_text(source: bytes, node: Node | None) -> str:
    if node is None:
        return ""
    return source[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _coerce_config(
    config: TsConfig | Mapping[str, object] | None,
) -> TsConfig | None:
    if config is None or isinstance(config, TsConfig):
        return config
    return TsConfig.from_document(config)


def _resolve_specifier(
    current_path: str,
    specifier: str,
    inventory: frozenset[str],
    config: TsConfig | None,
) -> str | None:
    if not specifier:
        return None
    clean = specifier.split("?", 1)[0].split("#", 1)[0]
    if not clean:
        return None
    if clean.startswith("."):
        parent = PurePosixPath(current_path).parent.as_posix()
        base = posixpath.normpath(posixpath.join(parent, clean))
        return _match_inventory(inventory, base)
    if clean.startswith("/"):
        return _match_inventory(inventory, clean.lstrip("/"))
    if config is not None:
        for pattern, targets in _ordered_paths(config.paths):
            capture = _match_pattern(pattern, clean)
            if capture is None:
                continue
            for target in targets:
                candidate = target.replace("*", capture)
                base = posixpath.normpath(posixpath.join(config.base_url, candidate))
                found = _match_inventory(inventory, base)
                if found is not None:
                    return found
        base = posixpath.normpath(posixpath.join(config.base_url, clean))
        found = _match_inventory(inventory, base)
        if found is not None:
            return found
    return None


def _ordered_paths(
    paths: Mapping[str, tuple[str, ...]],
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    return tuple(
        sorted(
            paths.items(),
            key=lambda item: len(item[0].split("*", 1)[0]),
            reverse=True,
        )
    )


def _match_pattern(pattern: str, specifier: str) -> str | None:
    if "*" not in pattern:
        return "" if pattern == specifier else None
    prefix, suffix = pattern.split("*", 1)
    if not specifier.startswith(prefix) or not specifier.endswith(suffix):
        return None
    if len(specifier) < len(prefix) + len(suffix):
        return None
    end = len(specifier) - len(suffix) if suffix else len(specifier)
    return specifier[len(prefix) : end]


def _match_inventory(inventory: frozenset[str], base: str) -> str | None:
    for candidate in _candidates(base):
        if candidate in inventory:
            return candidate
    return None


def _candidates(base: str) -> tuple[str, ...]:
    if not base or base == ".":
        return ()
    normalized = _normalize(base)
    candidates: list[str] = [normalized]
    if not normalized.endswith(_SOURCE_SUFFIXES):
        candidates.extend(f"{normalized}{suffix}" for suffix in _PROBE_EXTENSIONS)
    if normalized.endswith(tuple(_SCRIPT_SUFFIXES)):
        stem = normalized.rsplit(".", 1)[0]
        candidates.extend(f"{stem}{suffix}" for suffix in _PROBE_EXTENSIONS)
    candidates.extend(f"{normalized}/{name}" for name in _INDEX_FILES)
    return tuple(dict.fromkeys(candidates))


def _normalize(path: str) -> str:
    return posixpath.normpath(path.replace("\\", "/"))


def _join_path(directory: str, path: str) -> str:
    return _normalize(posixpath.join(directory, path))


def _targets(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)):
        items = cast("Sequence[object]", value)
        if all(isinstance(item, str) for item in items):
            return tuple(item for item in items if isinstance(item, str))
    return ()


def _syntax_diagnostic(path: str, source: bytes, root: Node) -> Diagnostic:
    problem = _first_problem(root) or root
    missing = problem.is_missing
    near = source[problem.start_byte : problem.end_byte][:40].decode("utf-8", "replace")
    if missing:
        message = f"TypeScript syntax error: missing {problem.type}"
    elif near:
        message = f"TypeScript syntax error near {near!r}"
    else:
        message = "TypeScript syntax error"
    return Diagnostic(
        path=path,
        kind=_SYNTAX_ERROR_KIND,
        message=message,
        line=problem.start_point.row + 1,
        column=problem.start_point.column + 1,
        end_line=problem.end_point.row + 1,
        end_column=problem.end_point.column + 1,
        start_byte=problem.start_byte,
        end_byte=problem.end_byte,
    )


def _first_problem(node: Node) -> Node | None:
    if node.is_error or node.is_missing:
        return node
    for child in node.children:
        if child.has_error or child.is_missing:
            found = _first_problem(child)
            if found is not None:
                return found
    return None
