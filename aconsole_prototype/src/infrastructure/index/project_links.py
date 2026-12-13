"""Resolve saved imports against the modules of the whole project."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from application.context.python_symbol_parser import ImportRef, ParseResult
from infrastructure.index.csharp_symbol_parser import resolve_local_imports as resolve_cs
from infrastructure.index.rust_symbol_parser import resolve_local_imports as resolve_rs
from infrastructure.persistence.code_link_dto import SavedImport, SavedLinks

type _Resolve = Callable[[Mapping[str, ParseResult]], dict[str, ParseResult]]
_RESOLVERS: tuple[tuple[str, str, _Resolve], ...] = (
    ("rust", ".rs", resolve_rs), ("csharp", ".cs", resolve_cs))


def resolve(links: SavedLinks) -> list[tuple[str, str | None]]:
    """Pair every import with the file it names. Python names a file by itself."""
    by_path: dict[str, list[SavedImport]] = {}
    for item in links.imports:
        by_path.setdefault(item.path, []).append(item)
    targets = {item.symbol_id: item.hint for item in links.imports}
    for language, suffix, resolver in _RESOLVERS:
        modules = links.modules.get(language)
        if modules is None:
            continue
        files = {path: ParseResult(
            path, (), tuple(_ref(item.specifier, item.hint) for item in by_path.get(path, ()))
            + tuple(_ref(name.replace(".", "::"), None) for name, external in declared if external),
            (), tuple(name for name, _ in declared)) for path, declared in modules.items()}
        resolved = resolver(files)
        for path, items in by_path.items():
            if path.endswith(suffix) and path in resolved:
                found = resolved[path].imports[:len(items)]
                targets.update((item.symbol_id, ref.resolved_path)
                               for item, ref in zip(items, found, strict=True))
    return list(targets.items())


def _ref(specifier: str, hint: str | None) -> ImportRef:
    return ImportRef(specifier, specifier.rpartition("::")[2], None, 0, specifier or None, hint,
                     0, 0, 1)
