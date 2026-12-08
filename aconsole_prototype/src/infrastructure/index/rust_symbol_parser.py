"""Extract Rust declarations and module dependencies from one syntax tree.

``parse_rust`` builds one tree-sitter parse tree and walks item declarations:
modules, ``use`` directives, implementations, traits, and functions. A symbol
qualname carries the module path, the enclosing trait or implementation, and
the function name, so methods from different ``impl`` blocks stay distinct.

``mod name;`` declarations and ``use`` paths become :class:`ImportRef`
records. Grouped lists are expanded one binding at a time and ``as`` aliases
are kept on the reference. A ``use`` wildcard stays an unconfirmed reference
with no ``resolved_path``. Local ``crate``, ``self`` and ``super`` paths are
mapped to the project-relative module file when the target module is declared
in the same file; :func:`resolve_local_imports` performs the same step across
a parsed batch and only confirms files that exist in that batch.

Positions follow the index convention: lines are 1-based, UTF-8 byte offsets
are 0-based, and a range is half-open. Tree-sitter reports byte offsets, so a
declaration range is copied from its node. A tree with any error returns one
diagnostic and no symbols or imports, which keeps the previous index
generation in place.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import final

import tree_sitter_rust
from tree_sitter import Language, Node, Parser

from infrastructure.index.python_symbol_parser import (
    Diagnostic,
    ImportRef,
    ParseResult,
    Symbol,
)
from infrastructure.index.tree_sitter_gate import parse_lock

_SYNTAX_ERROR_KIND = "rust_syntax_error"

_LANGUAGE = Language(tree_sitter_rust.language())

_FUNCTION_TYPES: frozenset[str] = frozenset({"function_item", "function_signature_item"})
_CONTAINER_TYPES: frozenset[str] = frozenset(
    {"source_file", "declaration_list", "block", "foreign_mod_item", "extern_mod_item"}
)
_COMMENT_TYPES: frozenset[str] = frozenset({"line_comment", "block_comment"})
_PATH_ATTRIBUTE = re.compile(r'#\s*\[\s*path\s*=\s*"([^"]+)"\s*\]')


@dataclass(frozen=True, slots=True)
class _ModuleContext:
    """Where a file lives relative to the crate root."""

    root: str
    path: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _UseLeaf:
    """One expanded binding from a possibly grouped ``use`` directive."""

    segments: tuple[str, ...]
    alias: str | None
    wildcard: bool


@dataclass(frozen=True, slots=True)
class _ModuleTarget:
    """One ``mod name;`` declaration that points at another file."""

    module: tuple[str, ...]
    file: str
    start_byte: int
    end_byte: int
    line: int


def parse_rust(path: str, source: bytes) -> ParseResult:
    """Parse ``source`` as the Rust file at project-relative ``path``."""
    with parse_lock:
        tree = Parser(_LANGUAGE).parse(source)
        root = tree.root_node
        if root.has_error:
            return ParseResult(
                path=path,
                symbols=(),
                imports=(),
                diagnostics=(_syntax_diagnostic(path, source, root),),
            )
        collector = _Collector(path, source)
        return collector.collect(root)


def resolve_local_imports(records: Mapping[str, ParseResult]) -> dict[str, ParseResult]:
    """Return ``records`` with Rust module imports resolved inside the batch.

    A path is confirmed only when its module file is present in ``records``.
    External crates and modules that are not in the batch stay unresolved, and
    a glob never becomes a confirmed edge.
    """
    modules = _record_modules(records)
    resolved: dict[str, ParseResult] = {}
    for path, record in records.items():
        if not record.is_valid:
            resolved[path] = record
            continue
        context = _module_context(path)
        imports = tuple(
            replace(ref, resolved_path=_resolve_ref(ref, context, modules, records))
            for ref in record.imports
        )
        resolved[path] = replace(record, imports=imports)
    return resolved


def module_index(results: Iterable[ParseResult]) -> dict[str, str]:
    """Map every known Rust module path to the file that owns it."""
    records = {result.path: result for result in results if result.is_valid}
    return {
        ".".join(parts) if parts else "crate": path
        for parts, path in _record_modules(records).items()
    }


@final
class _Collector:
    """Mutable walk state for one parsed Rust file."""

    def __init__(self, path: str, source: bytes) -> None:
        self.path = path
        self.source = source
        self.context = _module_context(path)
        self.symbols: list[Symbol] = []
        self.uses: list[_UseLeaf] = []
        self.use_nodes: list[Node] = []
        self.modules: dict[tuple[str, ...], str] = {self.context.path: path}
        self.module_targets: list[_ModuleTarget] = []
        self.namespaces: list[str] = []
        self._seen_namespaces: set[str] = set()

    def collect(self, root: Node) -> ParseResult:
        self._visit(root, self.context.path, ())
        imports = self._imports()
        return ParseResult(
            path=self.path,
            symbols=tuple(self.symbols),
            imports=imports,
            diagnostics=(),
            namespaces=tuple(self.namespaces),
        )

    def _visit(self, node: Node, module: tuple[str, ...], names: tuple[str, ...]) -> None:
        kind = node.type
        if kind in _CONTAINER_TYPES:
            for child in node.named_children:
                self._visit(child, module, names)
            return

        if kind == "mod_item":
            self._visit_module(node, module)
            return

        if kind == "use_declaration":
            self._visit_use(node)
            return

        if kind == "impl_item":
            self._visit_impl(node, module, names)
            return

        if kind == "trait_item":
            trait = _text(node.child_by_field_name("name"), self.source).strip()
            body = node.child_by_field_name("body")
            if trait and body is not None:
                self._visit(body, module, (*names, trait))
            return

        if kind in _FUNCTION_TYPES:
            self._visit_function(node, module, names)
            return

    def _visit_module(self, node: Node, module: tuple[str, ...]) -> None:
        name = _text(node.child_by_field_name("name"), self.source).strip()
        if not name:
            return
        declared = (*module, name)
        self._register_namespace(declared)
        body = node.child_by_field_name("body")
        if body is not None:
            self.modules[declared] = self.path
            self._visit(body, declared, ())
            return
        explicit = _path_attribute(node, self.source)
        if explicit is not None:
            target = explicit
        else:
            target = _module_file_candidates(self.context.root, declared)[0]
        self.modules[declared] = target
        self.module_targets.append(
            _ModuleTarget(
                module=declared,
                file=target,
                start_byte=node.start_byte,
                end_byte=node.end_byte,
                line=node.start_point.row + 1,
            )
        )

    def _visit_use(self, node: Node) -> None:
        argument = node.child_by_field_name("argument")
        if argument is None:
            return
        leaves = _expand_use(argument, (), self.source)
        for _leaf in leaves:
            self.uses.append(_leaf)
            self.use_nodes.append(node)

    def _visit_impl(
        self,
        node: Node,
        module: tuple[str, ...],
        names: tuple[str, ...],
    ) -> None:
        type_name = _type_name(node.child_by_field_name("type"), self.source)
        trait_name = _type_name(node.child_by_field_name("trait"), self.source)
        prefix = tuple(part for part in (type_name, trait_name) if part)
        body = node.child_by_field_name("body")
        if body is not None:
            self._visit(body, module, (*names, *prefix))

    def _visit_function(
        self,
        node: Node,
        module: tuple[str, ...],
        names: tuple[str, ...],
    ) -> None:
        name = _text(node.child_by_field_name("name"), self.source).strip()
        if not name:
            return
        self.symbols.append(
            Symbol(
                id=f"{self.path}::{'.'.join((*module, *names, name))}::{node.start_byte}",
                path=self.path,
                kind=_function_kind(node, is_method=bool(names)),
                qualname=".".join((*module, *names, name)),
                signature=_signature(node, self.source),
                start_byte=node.start_byte,
                end_byte=node.end_byte,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
            )
        )
        body = node.child_by_field_name("body")
        if body is not None:
            self._visit(body, module, (*names, name))

    def _register_namespace(self, module: tuple[str, ...]) -> None:
        namespace = ".".join(module)
        if namespace and namespace not in self._seen_namespaces:
            self._seen_namespaces.add(namespace)
            self.namespaces.append(namespace)

    def _imports(self) -> tuple[ImportRef, ...]:
        use_refs = tuple(
            _use_ref(node, leaf, self.context, self.modules)
            for node, leaf in zip(self.use_nodes, self.uses, strict=True)
        )
        use_targets = {
            ref.resolved_path for ref in use_refs if ref.resolved_path is not None
        }
        mod_refs = tuple(
            _mod_ref(target, self.context, self.modules)
            for target in self.module_targets
            if target.file not in use_targets
        )
        ordered = [*use_refs, *mod_refs]
        ordered.sort(key=lambda ref: (ref.start_byte, ref.end_byte))
        return tuple(ordered)


def _expand_use(node: Node, prefix: tuple[str, ...], source: bytes) -> list[_UseLeaf]:
    kind = node.type
    if kind == "use_as_clause":
        path_node = node.child_by_field_name("path")
        alias_node = node.child_by_field_name("alias")
        alias = _text(alias_node, source).strip() or None
        if path_node is None:
            return []
        if path_node.type == "self":
            return [_UseLeaf(prefix, alias, False)] if prefix else []
        return [_UseLeaf((*prefix, *_path_segments(path_node, source)), alias, False)]

    if kind == "scoped_use_list":
        path_node = node.child_by_field_name("path")
        base = (
            (*prefix, *_path_segments(path_node, source))
            if path_node is not None
            else prefix
        )
        list_node = node.child_by_field_name("list")
        if list_node is None:
            return []
        leaves: list[_UseLeaf] = []
        for child in list_node.named_children:
            leaves.extend(_expand_use(child, base, source))
        return leaves

    if kind == "use_list":
        leaves = []
        for child in node.named_children:
            leaves.extend(_expand_use(child, prefix, source))
        return leaves

    if kind == "use_wildcard":
        return [_UseLeaf((*prefix, *_path_segments(node, source)), None, True)]

    if kind == "self":
        return [_UseLeaf(prefix, None, False)] if prefix else []

    return [_UseLeaf((*prefix, *_path_segments(node, source)), None, False)]


def _path_segments(node: Node, source: bytes) -> tuple[str, ...]:
    kind = node.type
    if kind in {"identifier", "type_identifier", "crate", "self", "super"}:
        return (_text(node, source).strip(),)
    if kind in {"scoped_identifier", "scoped_type_identifier"}:
        path_node = node.child_by_field_name("path")
        name_node = node.child_by_field_name("name")
        left = _path_segments(path_node, source) if path_node is not None else ()
        raw = _text(name_node if name_node is not None else node, source)
        right = tuple(part for part in raw.lstrip(":").split("::") if part)
        return (*left, *right)
    if kind == "use_wildcard":
        children = node.named_children
        return _path_segments(children[0], source) if children else ()
    if kind == "use_as_clause":
        path_node = node.child_by_field_name("path")
        return _path_segments(path_node, source) if path_node is not None else ()
    raw = _text(node, source).strip()
    return (raw,) if raw else ()


def _use_ref(
    node: Node,
    leaf: _UseLeaf,
    context: _ModuleContext,
    modules: Mapping[tuple[str, ...], str],
) -> ImportRef:
    segments = tuple(part for part in leaf.segments if part)
    if leaf.wildcard:
        module = "::".join(segments) or None
        specifier = f"{module}::*" if module else "*"
        name = "*"
        resolved_path = None
    elif segments:
        name = segments[-1]
        module = "::".join(segments[:-1]) or None
        specifier = "::".join(segments)
        resolved_path = _resolve_specifier(specifier, context.path, modules)
    else:
        name = None
        module = None
        specifier = ""
        resolved_path = None
    return ImportRef(
        specifier=specifier,
        name=name,
        alias=leaf.alias,
        level=0,
        module=module,
        resolved_path=resolved_path,
        start_byte=node.start_byte,
        end_byte=node.end_byte,
        line=node.start_point.row + 1,
    )


def _mod_ref(
    target: _ModuleTarget,
    context: _ModuleContext,
    modules: Mapping[tuple[str, ...], str],
) -> ImportRef:
    specifier = "::".join(target.module)
    return ImportRef(
        specifier=specifier,
        name=target.module[-1] if target.module else None,
        alias=None,
        level=0,
        module="::".join(target.module[:-1]) or None,
        resolved_path=_resolve_specifier(specifier, context.path, modules),
        start_byte=target.start_byte,
        end_byte=target.end_byte,
        line=target.line,
    )


def _resolve_ref(
    ref: ImportRef,
    context: _ModuleContext,
    modules: Mapping[tuple[str, ...], str],
    records: Mapping[str, ParseResult],
) -> str | None:
    if ref.name == "*" or ref.specifier.endswith("::*"):
        return None
    resolved = _resolve_specifier(ref.specifier, context.path, modules)
    if resolved is None and ref.resolved_path in records:
        return ref.resolved_path
    return resolved


def _resolve_specifier(
    specifier: str,
    current: tuple[str, ...],
    modules: Mapping[tuple[str, ...], str],
) -> str | None:
    parts = tuple(part for part in specifier.split("::") if part and part != "*")
    if not parts:
        return None
    direct = modules.get(parts)
    if direct is not None:
        return direct
    expanded = _expand_relative(parts, current)
    if expanded is None:
        return None
    for length in range(len(expanded), 0, -1):
        found = modules.get(expanded[:length])
        if found is not None:
            return found
    return modules.get(expanded)


def _expand_relative(
    parts: tuple[str, ...],
    current: tuple[str, ...],
) -> tuple[str, ...] | None:
    head = parts[0]
    if head == "crate":
        return parts[1:]
    if head == "self":
        return (*current, *parts[1:])
    if head == "super":
        base = current
        index = 0
        while index < len(parts) and parts[index] == "super":
            if base:
                base = base[:-1]
            index += 1
        return (*base, *parts[index:])
    return None


def _record_modules(records: Mapping[str, ParseResult]) -> dict[tuple[str, ...], str]:
    paths = set(records)
    modules: dict[tuple[str, ...], str] = {}
    for path, record in records.items():
        if not record.is_valid:
            continue
        context = _module_context(path)
        _ = modules.setdefault(context.path, path)
        for namespace in record.namespaces:
            parts = tuple(part for part in namespace.split(".") if part)
            if not parts:
                continue
            candidates = _module_file_candidates(context.root, parts)
            existing = next((candidate for candidate in candidates if candidate in paths), None)
            if existing is not None:
                _ = modules.setdefault(parts, existing)
            elif not any(_is_module_ref(ref, parts) for ref in record.imports):
                _ = modules.setdefault(parts, path)
    return modules


def _is_module_ref(ref: ImportRef, parts: tuple[str, ...]) -> bool:
    return ref.specifier == "::".join(parts) and ref.name == (parts[-1] if parts else None)


def _module_context(path: str) -> _ModuleContext:
    pure = PurePosixPath(path)
    parts = pure.parts
    name = parts[-1] if parts else ""
    directory = parts[:-1]
    src_index = _last_src_index(directory)
    if src_index is not None:
        root_parts = directory[: src_index + 1]
        tail = directory[src_index + 1 :]
    else:
        root_parts = directory
        tail = ()

    if name in {"lib.rs", "main.rs"} or name == "mod.rs":
        module_parts = tail
    else:
        module_parts = (*tail, name.removesuffix(".rs"))
    return _ModuleContext(root="/".join(root_parts), path=module_parts)


def _last_src_index(directory: tuple[str, ...]) -> int | None:
    found: int | None = None
    for index, part in enumerate(directory):
        if part == "src":
            found = index
    return found


def _module_file_candidates(root: str, module: tuple[str, ...]) -> tuple[str, ...]:
    prefix = f"{root}/" if root else ""
    if not module:
        return (f"{prefix}lib.rs", f"{prefix}main.rs")
    stem = "/".join(module)
    return (f"{prefix}{stem}.rs", f"{prefix}{stem}/mod.rs")


def _path_attribute(node: Node, source: bytes) -> str | None:
    sibling = node.prev_named_sibling
    while sibling is not None and (
        sibling.type == "attribute_item" or sibling.type in _COMMENT_TYPES
    ):
        if sibling.type == "attribute_item":
            text = source[sibling.start_byte : sibling.end_byte].decode("utf-8", "replace")
            match = _PATH_ATTRIBUTE.search(text)
            if match is not None:
                return match.group(1).replace("\\", "/")
        sibling = sibling.prev_named_sibling
    return None


def _type_name(node: Node | None, source: bytes) -> str:
    if node is None:
        return ""
    kind = node.type
    if kind in {"type_identifier", "identifier"}:
        return _text(node, source).strip()
    base = node.child_by_field_name("type")
    if base is not None:
        found = _type_name(base, source)
        if found:
            return found
    name = node.child_by_field_name("name")
    if name is not None:
        found = _text(name, source).strip()
        if found:
            return found
    for child in reversed(node.named_children):
        found = _type_name(child, source)
        if found:
            return found
    return _text(node, source).strip()


def _function_kind(node: Node, *, is_method: bool) -> str:
    modifiers = next(
        (child for child in node.named_children if child.type == "function_modifiers"),
        None,
    )
    is_async = (
        modifiers is not None
        and any(child.type == "async" for child in modifiers.children)
    )
    if is_method:
        return "async_method" if is_async else "method"
    return "async_function" if is_async else "function"


def _signature(node: Node, source: bytes) -> str:
    end = node.end_byte
    body = node.child_by_field_name("body")
    if body is not None:
        end = body.start_byte
    text = source[node.start_byte:end].decode("utf-8", "replace").rstrip()
    while text.endswith(";"):
        text = text[:-1].rstrip()
    return text.strip()


def _text(node: Node | None, source: bytes) -> str:
    if node is None:
        return ""
    return source[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _syntax_diagnostic(path: str, source: bytes, root: Node) -> Diagnostic:
    problem = _first_problem(root) or root
    missing = problem.is_missing
    near = source[problem.start_byte : problem.end_byte][:40].decode("utf-8", "replace")
    if missing:
        message = f"Rust syntax error: missing {problem.type}"
    elif near:
        message = f"Rust syntax error near {near!r}"
    else:
        message = "Rust syntax error"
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
