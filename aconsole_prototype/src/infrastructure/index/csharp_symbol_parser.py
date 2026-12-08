"""Extract C# declarations and using directives from one syntax tree.

``parse_csharp`` builds one tree-sitter parse tree and walks only declaration
nodes: namespaces, file-scoped namespaces, type declarations, and their
methods. A symbol qualname carries the namespace and every enclosing type, so
the same ``C.M`` in two namespaces receives two different ids. Overloads keep
one qualname and are separated by their signature and start byte.

``using`` directives become :class:`ImportRef` records. An alias is stored on
the reference, not folded into the target. Namespace targets are resolved only
when the caller passes a namespace inventory; an unknown namespace therefore
never invents a local file path. :func:`namespace_index` and
:func:`resolve_local_imports` perform that step for a parsed batch.

Positions follow the index convention: lines are 1-based, UTF-8 byte offsets
are 0-based, and a range is half-open. Tree-sitter already reports byte
offsets, so a declaration range is copied from its node. A tree with any error
returns one diagnostic and no symbols or imports, which keeps the previous
index generation in place.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace

import tree_sitter_c_sharp
from tree_sitter import Language, Node, Parser

from infrastructure.index.python_symbol_parser import (
    Diagnostic,
    ImportRef,
    ParseResult,
    Symbol,
)
from infrastructure.index.tree_sitter_gate import parse_lock

_SYNTAX_ERROR_KIND = "csharp_syntax_error"

_TYPE_KINDS: dict[str, str] = {
    "class_declaration": "class",
    "struct_declaration": "struct",
    "interface_declaration": "interface",
    "enum_declaration": "enum",
    "record_declaration": "record",
    "delegate_declaration": "delegate",
}

_MEMBER_KINDS: dict[str, str] = {
    "method_declaration": "method",
    "constructor_declaration": "constructor",
    "destructor_declaration": "destructor",
    "operator_declaration": "operator",
    "conversion_operator_declaration": "conversion_operator",
}

_LANGUAGE = Language(tree_sitter_c_sharp.language())


def parse_csharp(
    path: str,
    source: bytes,
    *,
    local_namespaces: Mapping[str, str] | None = None,
) -> ParseResult:
    """Parse ``source`` as the C# file at project-relative ``path``.

    ``local_namespaces`` maps a declared namespace to the project-relative
    file that declares it. When it is absent, using references keep their
    target text and leave ``resolved_path`` empty.
    """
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

        symbols: list[Symbol] = []
        imports: list[ImportRef] = []
        namespaces: list[str] = []
        _visit_compilation_unit(
            root,
            path,
            source,
            (),
            (),
            symbols,
            imports,
            namespaces,
            local_namespaces or {},
        )
        return ParseResult(
            path=path,
            symbols=tuple(symbols),
            imports=tuple(imports),
            diagnostics=(),
            namespaces=tuple(namespaces),
        )


def namespace_index(results: Iterable[ParseResult]) -> dict[str, str]:
    """Map every declared namespace to the first file that declares it."""
    index: dict[str, str] = {}
    for result in results:
        if not result.is_valid:
            continue
        for namespace in result.namespaces:
            if namespace not in index:
                index[namespace] = result.path
    return index


def resolve_local_imports(records: Mapping[str, ParseResult]) -> dict[str, ParseResult]:
    """Return the records with namespace imports resolved inside ``records``.

    A target that names a namespace, or a type or member inside one, points at
    the file that declares the namespace. A target outside the inventory stays
    unresolved instead of becoming a fabricated local path.
    """
    index = namespace_index(records.values())
    return {
        path: replace(
            result,
            imports=tuple(
                replace(ref, resolved_path=_resolve_namespace(index, ref.module))
                for ref in result.imports
            ),
        )
        for path, result in records.items()
    }


def _visit_compilation_unit(
    node: Node,
    path: str,
    source: bytes,
    namespace: tuple[str, ...],
    enclosing_types: tuple[str, ...],
    symbols: list[Symbol],
    imports: list[ImportRef],
    namespaces: list[str],
    local_namespaces: Mapping[str, str],
) -> None:
    current_namespace = namespace
    for child in node.named_children:
        if child.type == "file_scoped_namespace_declaration":
            parts = _namespace_parts(source, child)
            current_namespace = (*namespace, *parts)
            namespaces.append(".".join(current_namespace))
            continue
        _visit_declaration(
            child,
            path,
            source,
            current_namespace,
            enclosing_types,
            symbols,
            imports,
            namespaces,
            local_namespaces,
        )


def _visit_declaration(
    node: Node,
    path: str,
    source: bytes,
    namespace: tuple[str, ...],
    enclosing_types: tuple[str, ...],
    symbols: list[Symbol],
    imports: list[ImportRef],
    namespaces: list[str],
    local_namespaces: Mapping[str, str],
) -> None:
    if node.type == "using_directive":
        imports.append(_import_ref(node, source, local_namespaces))
        return

    if node.type == "namespace_declaration":
        parts = _namespace_parts(source, node)
        declared = (*namespace, *parts)
        namespaces.append(".".join(declared))
        body = node.child_by_field_name("body")
        if body is not None:
            _visit_container(
                body,
                path,
                source,
                declared,
                enclosing_types,
                symbols,
                imports,
                namespaces,
                local_namespaces,
            )
        return

    type_kind = _TYPE_KINDS.get(node.type)
    if type_kind is not None:
        _visit_type(
            node,
            type_kind,
            path,
            source,
            namespace,
            enclosing_types,
            symbols,
            imports,
            namespaces,
            local_namespaces,
        )
        return

    member_kind = _MEMBER_KINDS.get(node.type)
    if member_kind is not None:
        _append_member(node, member_kind, path, source, namespace, enclosing_types, symbols)


def _visit_container(
    node: Node,
    path: str,
    source: bytes,
    namespace: tuple[str, ...],
    enclosing_types: tuple[str, ...],
    symbols: list[Symbol],
    imports: list[ImportRef],
    namespaces: list[str],
    local_namespaces: Mapping[str, str],
) -> None:
    for child in node.named_children:
        _visit_declaration(
            child,
            path,
            source,
            namespace,
            enclosing_types,
            symbols,
            imports,
            namespaces,
            local_namespaces,
        )


def _visit_type(
    node: Node,
    kind: str,
    path: str,
    source: bytes,
    namespace: tuple[str, ...],
    enclosing_types: tuple[str, ...],
    symbols: list[Symbol],
    imports: list[ImportRef],
    namespaces: list[str],
    local_namespaces: Mapping[str, str],
) -> None:
    name = _text(source, node.child_by_field_name("name")).strip()
    if not name:
        return
    declared = (*namespace, *enclosing_types, name)
    _append_symbol(node, kind, path, source, declared, symbols)
    body = node.child_by_field_name("body")
    if body is not None:
        _visit_container(
            body,
            path,
            source,
            namespace,
            (*enclosing_types, name),
            symbols,
            imports,
            namespaces,
            local_namespaces,
        )


def _append_member(
    node: Node,
    kind: str,
    path: str,
    source: bytes,
    namespace: tuple[str, ...],
    enclosing_types: tuple[str, ...],
    symbols: list[Symbol],
) -> None:
    name = _member_name(node, kind, source)
    if not name:
        return
    _append_symbol(node, kind, path, source, (*namespace, *enclosing_types, name), symbols)


def _append_symbol(
    node: Node,
    kind: str,
    path: str,
    source: bytes,
    declared: tuple[str, ...],
    symbols: list[Symbol],
) -> None:
    qualname = ".".join(declared)
    symbols.append(
        Symbol(
            id=f"{path}::{qualname}::{node.start_byte}",
            path=path,
            kind=kind,
            qualname=qualname,
            signature=_signature(node, source),
            start_byte=node.start_byte,
            end_byte=node.end_byte,
            start_line=node.start_point.row + 1,
            end_line=node.end_point.row + 1,
        )
    )


def _member_name(node: Node, kind: str, source: bytes) -> str:
    name = _text(source, node.child_by_field_name("name")).strip()
    if name:
        return name
    if kind == "operator":
        operator = _text(source, node.child_by_field_name("operator")).strip()
        return f"operator{operator}" if operator else "operator"
    if kind == "conversion_operator":
        return "operator"
    return ""


def _namespace_parts(source: bytes, node: Node) -> tuple[str, ...]:
    name = _text(source, node.child_by_field_name("name")).strip()
    if not name:
        return ()
    return tuple(part for part in name.split(".") if part)


def _signature(node: Node, source: bytes) -> str:
    end = node.end_byte
    body = node.child_by_field_name("body")
    if body is not None:
        end = body.start_byte
    text = source[node.start_byte:end].decode("utf-8", "replace").rstrip()
    while text.endswith(";"):
        text = text[:-1].rstrip()
    return text


def _import_ref(
    node: Node,
    source: bytes,
    local_namespaces: Mapping[str, str],
) -> ImportRef:
    alias_node = node.child_by_field_name("name")
    has_alias = alias_node is not None and any(child.type == "=" for child in node.children)
    target_node = _using_target(node, alias_node if has_alias else None)
    target = _text(source, target_node).strip()
    alias = _text(source, alias_node).strip() if has_alias and alias_node is not None else None
    return ImportRef(
        specifier=target,
        name=None,
        alias=alias or None,
        level=0,
        module=target or None,
        resolved_path=_resolve_namespace(local_namespaces, target or None),
        start_byte=node.start_byte,
        end_byte=node.end_byte,
        line=node.start_point.row + 1,
    )


def _using_target(node: Node, alias: Node | None) -> Node | None:
    named = node.named_children
    candidates = [child for child in named if alias is None or child.id != alias.id]
    return candidates[-1] if candidates else None


def _resolve_namespace(index: Mapping[str, str], target: str | None) -> str | None:
    if not target:
        return None
    candidate = target.removeprefix("global::")
    while candidate:
        resolved = index.get(candidate)
        if resolved is not None:
            return resolved
        if "." not in candidate:
            return None
        candidate = candidate.rsplit(".", 1)[0]
    return None


def _text(source: bytes, node: Node | None) -> str:
    if node is None:
        return ""
    return source[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _syntax_diagnostic(path: str, source: bytes, root: Node) -> Diagnostic:
    problem = _first_problem(root) or root
    missing = problem.is_missing
    near = source[problem.start_byte : problem.end_byte][:40].decode("utf-8", "replace")
    if missing:
        message = f"C# syntax error: missing {problem.type}"
    elif near:
        message = f"C# syntax error near {near!r}"
    else:
        message = "C# syntax error"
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
