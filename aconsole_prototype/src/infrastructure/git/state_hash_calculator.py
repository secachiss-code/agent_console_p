"""Compute the invariant Git tree digest for a gate receipt (I14).

A Gate Blast runs against one fixed commit. The receipt must stay valid when a
later commit only adds the report or log files that the frozen plan declared as
artifacts. :func:`hash_state` therefore hashes the verified Git tree while
leaving out exactly those declared paths.

Every included entry contributes its path, mode, object type, and object ID.
Entries are sorted by the UTF-8 bytes of the path before serialization, so the
order in which a Git adapter yields them can never change the digest. Each of
the four fields is framed with a big-endian 32-bit length, which keeps the
encoding unambiguous even when a path contains newlines, colons, or bytes that
look like a delimiter.

Artifacts are matched by path components, not by a substring or a glob. A
declaration covers itself and any path below it, so a directory scope such as
``logs/`` (or ``logs``) matches ``logs/a`` but never ``logs2/a``. A file
declaration such as ``reports/PL-2.md`` matches that file and never the
sibling ``reports/PL-2.md.bak``.

The verified commit OID is deliberately not part of this digest. A report-only
commit moves ``HEAD`` while the checked tree stays the same, so the receipt
stores the verified OID as separate provenance instead of folding it into the
state key.
"""

from __future__ import annotations

import hashlib
import struct
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import cast

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

__all__ = [
    "ArtifactMatcher",
    "STATE_HASH_SCHEMA",
    "TREE_HASH_MAGIC",
    "TreeEntry",
    "hash_state",
    "is_declared_artifact",
]

STATE_HASH_SCHEMA = "ACONSOLE-TREE/1"
TREE_HASH_MAGIC = STATE_HASH_SCHEMA.encode("ascii") + b"\n"

_FIELD_LENGTH = struct.Struct(">I")
_GIT_OBJECT_KINDS = frozenset({"blob", "tree", "commit", "tag"})
_MISSING = object()


@dataclass(frozen=True, slots=True, init=False)
class TreeEntry:
    """One fixed Git tree entry that can participate in a state hash.

    The canonical fields are ``path``, ``mode``, ``oid``, and ``kind``. Git's
    spelling ``type`` (and the aliases ``object_type``/``entry_type``) is
    accepted for the object kind, while ``digest``/``object_id``/``sha`` are
    accepted for the object ID. The aliases keep adapters and fixtures usable
    without a translation layer.
    """

    path: str
    mode: str
    oid: str
    kind: str

    def __init__(
        self,
        path: object = "",
        mode: object = "100644",
        oid: object = "",
        kind: object = "",
        *,
        type: object = "",
        type_: object = "",
        object_type: object = "",
        entry_type: object = "",
        entry_kind: object = "",
        git_type: object = "",
        digest: object = "",
        object_id: object = "",
        sha: object = "",
        oid_hex: object = "",
    ) -> None:
        resolved_path = _text(path, "path")
        if not resolved_path or "\x00" in resolved_path:
            raise ValueError("tree entry path must be a non-empty string")
        _ = _components(resolved_path)

        resolved_mode = _text(mode, "mode")
        if not resolved_mode:
            raise ValueError("tree entry mode must be a non-empty string")

        resolved_oid = _first_text(
            oid,
            digest,
            object_id,
            sha,
            oid_hex,
            what="oid",
        )
        if not resolved_oid:
            raise ValueError("tree entry oid must be a non-empty string")

        resolved_kind = (
            _first_text(
                kind,
                type,
                type_,
                object_type,
                entry_type,
                entry_kind,
                git_type,
                what="object type",
                required=False,
            )
            or "blob"
        )

        # Accept both ``(path, mode, oid, kind)`` and ``(path, mode, kind,
        # oid)`` positional spellings. Git object kinds are a closed vocabulary,
        # so a type in the ``oid`` slot can be swapped without guessing.
        if resolved_oid in _GIT_OBJECT_KINDS and resolved_kind not in _GIT_OBJECT_KINDS:
            resolved_oid, resolved_kind = resolved_kind, resolved_oid

        object.__setattr__(self, "path", resolved_path)
        object.__setattr__(self, "mode", resolved_mode)
        object.__setattr__(self, "oid", resolved_oid)
        object.__setattr__(self, "kind", resolved_kind)

    @property
    def type(self) -> str:
        """Alias for Git's object type spelling."""
        return self.kind

    @property
    def object_type(self) -> str:
        """Alias for :attr:`kind`."""
        return self.kind

    @property
    def entry_type(self) -> str:
        """Alias for :attr:`kind`."""
        return self.kind

    @property
    def digest(self) -> str:
        """Alias for :attr:`oid`."""
        return self.oid

    @property
    def object_id(self) -> str:
        """Alias for :attr:`oid`."""
        return self.oid

    @property
    def sha(self) -> str:
        """Alias for :attr:`oid`."""
        return self.oid

    def canonical(self) -> tuple[bytes, bytes, bytes, bytes]:
        """Return the four canonical fields as UTF-8 bytes."""
        return (
            self.path.encode("utf-8"),
            self.mode.encode("ascii", errors="strict"),
            self.kind.encode("ascii", errors="strict"),
            self.oid.encode("ascii", errors="strict"),
        )


@dataclass(frozen=True, slots=True, init=False)
class ArtifactMatcher:
    """Match only the artifact paths declared by the frozen plan.

    ``paths`` keeps the declarations as supplied. Internally each declaration
    is normalized into path components. Matching never consults the filesystem
    and never treats a path as a glob or a substring, so a declaration cannot
    accidentally swallow a sibling such as ``reports/PL-2.md.bak``.
    """

    paths: tuple[str, ...]
    _rules: tuple[tuple[str, ...], ...] = field(repr=False)

    def __init__(
        self,
        paths: object = (),
        *,
        artifacts: object = None,
        artifact_paths: object = None,
        patterns: object = None,
        scopes: object = None,
        declared: object = None,
        frozen: object = None,
    ) -> None:
        supplied: list[str] = []
        for candidate in (paths, artifacts, artifact_paths, patterns, scopes, declared, frozen):
            if candidate is not None:
                supplied.extend(_artifact_paths(candidate))

        kept: list[str] = []
        rules: list[tuple[str, ...]] = []
        for raw in supplied:
            components = _components(raw)
            if not components:
                continue
            kept.append(raw)
            rules.append(components)

        object.__setattr__(self, "paths", tuple(kept))
        object.__setattr__(self, "_rules", tuple(rules))

    @classmethod
    def from_paths(cls, paths: object) -> ArtifactMatcher:
        """Build a matcher from one path or a collection of paths."""
        return cls(paths)

    @classmethod
    def from_freeze(cls, items: object) -> ArtifactMatcher:
        """Build a matcher from freeze contracts or nodes with ``artifact_paths``."""
        return cls(items)

    @classmethod
    def from_artifact_paths(cls, paths: object) -> ArtifactMatcher:
        """Alias for :meth:`from_paths` with the freeze contract's vocabulary."""
        return cls(paths)

    def matches(self, path: str | bytes) -> bool:
        """Return whether ``path`` is one of the declared artifacts."""
        components = _components(_text(path, "path"))
        return any(components[: len(rule)] == rule for rule in self._rules)

    def is_declared_artifact(self, path: str | bytes) -> bool:
        """Alias for :meth:`matches`."""
        return self.matches(path)

    def excludes(self, path: str | bytes) -> bool:
        """Alias for :meth:`matches`."""
        return self.matches(path)

    def __contains__(self, path: object) -> bool:
        return isinstance(path, (str, bytes)) and self.matches(path)

    def __call__(self, path: str | bytes) -> bool:
        return self.matches(path)

    def __len__(self) -> int:
        return len(self._rules)

    def __bool__(self) -> bool:
        return bool(self._rules)

    @property
    def artifact_paths(self) -> tuple[str, ...]:
        """Alias for :attr:`paths`, matching the freeze contract's field."""
        return self.paths

    @property
    def patterns(self) -> tuple[str, ...]:
        """Alias for :attr:`paths`, matching the receipt vocabulary."""
        return self.paths

    @property
    def is_empty(self) -> bool:
        """True when the frozen plan declared no artifacts."""
        return not self._rules


def hash_state(
    entries: Iterable[TreeEntry],
    artifacts: ArtifactMatcher | Iterable[str] | object = (),
) -> str:
    """Return the canonical SHA-256 digest of the declared non-artifact tree.

    ``entries`` is the already fixed Git tree as path/mode/type/OID records.
    Any input order is accepted; entries are sorted by the path's UTF-8 bytes
    and ties are broken by mode, object type, and OID. Artifacts declared in
    ``artifacts`` are removed by path components before hashing.
    """
    matcher = _resolve(artifacts)
    included = (entry for entry in _tree_entries(entries) if not _matches(matcher, entry.path))
    ordered = sorted(included, key=_sort_key)

    hasher = hashlib.sha256()
    hasher.update(TREE_HASH_MAGIC)
    for entry in ordered:
        for field_bytes in entry.canonical():
            hasher.update(_FIELD_LENGTH.pack(len(field_bytes)))
            hasher.update(field_bytes)
    return hasher.hexdigest()


def is_declared_artifact(
    path: str | bytes,
    artifacts: ArtifactMatcher | Iterable[str] | object = (),
) -> bool:
    """Return whether ``path`` is excluded by the supplied artifact matcher."""
    return _matches(_resolve(artifacts), path)


def _tree_entries(entries: Iterable[object]) -> Iterator[TreeEntry]:
    for entry in entries:
        if isinstance(entry, TreeEntry):
            yield entry
        elif isinstance(entry, Mapping):
            mapping = cast("Mapping[object, object]", entry)
            yield _entry_from_values(_string_mapping(mapping))
        else:
            yield _entry_from_values(_entry_values(entry))


def _string_mapping(raw: Mapping[object, object]) -> dict[str, object]:
    return {str(key): value for key, value in raw.items()}


def _entry_values(entry: object) -> dict[str, object]:
    raw_fields = getattr(entry, "__dataclass_fields__", None)
    if isinstance(raw_fields, Mapping):
        fields = cast("Mapping[object, object]", raw_fields)
        return {str(name): _attribute(entry, str(name)) for name in fields}
    values: dict[str, object] = {}
    for name in (
        "path",
        "mode",
        "oid",
        "digest",
        "object_id",
        "sha",
        "kind",
        "type",
        "object_type",
        "entry_type",
    ):
        value = getattr(entry, name, _MISSING)
        if value is not _MISSING:
            values[name] = cast("object", value)
    if "path" not in values:
        raise TypeError("tree entry must expose a path")
    return values


def _entry_from_values(values: Mapping[str, object]) -> TreeEntry:
    return TreeEntry(
        path=values.get("path", ""),
        mode=values.get("mode", "100644"),
        oid=_first_present(values, "oid", "digest", "object_id", "sha"),
        kind=_first_present(
            values,
            "kind",
            "type",
            "object_type",
            "entry_type",
        ),
    )


def _first_present(values: Mapping[str, object], *names: str) -> object:
    for name in names:
        value = values.get(name, _MISSING)
        if value is not _MISSING:
            return value
    return ""


def _attribute(value: object, name: str) -> object:
    return cast("object", getattr(value, name))


def _sort_key(entry: TreeEntry) -> tuple[bytes, bytes, bytes, bytes]:
    return entry.canonical()


def _matches(artifacts: object, path: str | bytes) -> bool:
    for name in ("is_declared_artifact", "matches", "excludes"):
        checker = getattr(artifacts, name, None)
        if callable(checker):
            visit = cast("Callable[[str | bytes], object]", checker)
            return bool(visit(path))
    return _matcher(artifacts).matches(path)


def _resolve(artifacts: object) -> object:
    """Normalize declarations once, so a one-shot iterable is not consumed by
    the first entry and a plain collection is not reparsed for every entry."""
    for name in ("is_declared_artifact", "matches", "excludes"):
        if callable(getattr(artifacts, name, None)):
            return artifacts
    return _matcher(artifacts)


def _matcher(artifacts: object) -> ArtifactMatcher:
    if isinstance(artifacts, ArtifactMatcher):
        return artifacts
    if artifacts is None:
        return ArtifactMatcher()
    return ArtifactMatcher(artifacts)


def _artifact_paths(value: object) -> list[str]:
    if value is None:
        return []
    nested = getattr(value, "artifact_paths", _MISSING)
    if nested is not _MISSING:
        return _artifact_paths(cast("object", nested))
    if isinstance(value, (str, bytes)):
        return [_text(value, "artifact path")]
    if isinstance(value, Mapping):
        mapping = cast("Mapping[object, object]", value)
        for key in ("artifact_paths", "paths", "artifacts", "patterns", "scopes"):
            if key in mapping:
                return _artifact_paths(mapping[key])
        return []
    if not isinstance(value, Iterable):
        return [_text(value, "artifact path")]
    paths: list[str] = []
    for item in value:
        paths.extend(_artifact_paths(item))
    return paths


def _components(path: str) -> tuple[str, ...]:
    components: list[str] = []
    for component in path.strip().split("/"):
        if component == "..":
            raise AconsoleError(
                code=ErrorCode.SCOPE_VIOLATION,
                category=ErrorCategory.DOMAIN,
                message=f"Path '{path}' contains a parent component",
            )
        if component in {"", "."}:
            continue
        components.append(component)
    return tuple(components)


def _text(value: object, what: str) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    raise TypeError(f"tree {what} must be a string")


def _first_text(*values: object, what: str, required: bool = True) -> str:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value:
            continue
        return _text(value, what)
    if required:
        raise ValueError(f"tree entry {what} must be a non-empty string")
    return ""
