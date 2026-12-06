"""Detect parallel edits of one vault note (I20).

The reconciler compares three immutable views of one note: the digest of the
common base revision, the revision currently stored in the database, and the
bytes currently found in the vault. It never writes a file and never advances
the plan state machine. Its only job is to choose one side or to report a
conflict with both references intact.

The decision table is deliberately small:

* ``local == remote`` -> ``unchanged``. This also covers two independent edits
  that happened to produce exactly the same bytes.
* ``remote == base`` -> ``accept_local``; the vault is the only edited side.
* ``local == base`` -> ``accept_remote``; the database is the only edited side.
* both sides moved away from the base and differ -> ``conflict``.

A note contains generated managed blocks between the ``aconsole:managed``
markers and user text outside them. Marker-looking lines inside a fenced code
block are user data and are never treated as block boundaries. The status shown
in the note is exposed for diagnostics, but a note edit is not an FSM event:
the authoritative node status still comes from the database caller.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import TypeGuard, override

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

__all__ = [
    "MANAGED_END",
    "MANAGED_START",
    "ContentDigest",
    "NoteRevision",
    "ReconcileDecision",
    "ReconcileKind",
    "reconcile",
    "reconcile_or_raise",
]

MANAGED_START = "<!-- aconsole:managed:start -->"
MANAGED_END = "<!-- aconsole:managed:end -->"

_MISSING = object()
_STATUS_KEYS = frozenset({"status", "plan_status", "node_status", "state", "статус"})


@dataclass(frozen=True, slots=True, init=False)
class ContentDigest:
    """A stable content fingerprint.

    ``value`` is normally lowercase hexadecimal SHA-256. Supplied strings are
    preserved as-is, so a caller may also use a database revision hash. The
    ``of``/``from_bytes`` helpers compute SHA-256 from raw note bytes.
    """

    value: str

    def __init__(
        self,
        value: object = "",
        *,
        digest: object = "",
        sha256: object = "",
        hexdigest: object = "",
        raw: object = "",
        hash: object = "",
        hash_value: object = "",
        content: object = _MISSING,
        data: object = _MISSING,
    ) -> None:
        supplied = _first_present(value, digest, sha256, hexdigest, raw, hash, hash_value)
        if supplied is _MISSING or supplied is None or supplied == "":
            payload = _first_present(content, data)
            if payload is _MISSING:
                raise _invalid("content digest must not be empty", check="digest")
            supplied = hashlib.sha256(_payload_bytes(payload)).hexdigest()
        resolved = _digest_text(supplied)
        if not resolved:
            raise _invalid("content digest must not be empty", check="digest")
        object.__setattr__(self, "value", resolved)

    @classmethod
    def of(cls, payload: object) -> ContentDigest:
        """Return the SHA-256 digest of raw note bytes or text."""
        if isinstance(payload, ContentDigest):
            return payload
        return cls(hashlib.sha256(_payload_bytes(payload)).hexdigest())

    @classmethod
    def from_bytes(cls, payload: object) -> ContentDigest:
        """Alias for :meth:`of` with a byte-oriented name."""
        return cls.of(payload)

    @classmethod
    def compute(cls, payload: object) -> ContentDigest:
        """Alias for :meth:`of` used by file-oriented callers."""
        return cls.of(payload)

    @classmethod
    def from_content(cls, payload: object) -> ContentDigest:
        """Alias for :meth:`of` used by note-oriented callers."""
        return cls.of(payload)

    @classmethod
    def from_text(cls, payload: object) -> ContentDigest:
        """Alias for :meth:`of` used by text-oriented callers."""
        return cls.of(payload)

    @property
    def digest(self) -> str:
        return self.value

    @property
    def hexdigest(self) -> str:
        return self.value

    @property
    def sha256(self) -> str:
        return self.value

    @property
    def hex(self) -> str:
        return self.value

    @property
    def hash(self) -> str:
        return self.value

    @override
    def __str__(self) -> str:
        return self.value

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, ContentDigest):
            return self.value == other.value
        if isinstance(other, str):
            return self.value == other
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self.value)


@dataclass(frozen=True, slots=True, init=False)
class NoteRevision:
    """One immutable side of a vault note.

    ``content`` is the full note as bytes. ``digest`` is normally computed from
    those bytes, but an adapter may supply the database revision hash instead.
    ``reference`` is the link reported on a conflict: a revision id, a file
    path, or another stable locator. ``plan_status`` is the database-owned
    status and is never derived from a user edit by the reconciler.
    """

    content: bytes
    digest: ContentDigest
    reference: str
    plan_status: str
    revision: int | None

    def __init__(
        self,
        content: object = _MISSING,
        reference: object = "",
        *,
        text: object = _MISSING,
        markdown: object = _MISSING,
        body: object = _MISSING,
        bytes: object = _MISSING,
        data: object = _MISSING,
        raw_content: object = _MISSING,
        note: object = _MISSING,
        digest: object = _MISSING,
        sha256: object = _MISSING,
        content_digest: object = _MISSING,
        revision_hash: object = _MISSING,
        hash: object = _MISSING,
        ref: object = _MISSING,
        revision_id: object = _MISSING,
        path: object = _MISSING,
        note_path: object = _MISSING,
        source: object = _MISSING,
        origin: object = _MISSING,
        status: object = _MISSING,
        plan_status: object = _MISSING,
        plan_state: object = _MISSING,
        node_status: object = _MISSING,
        revision: object = _MISSING,
        revision_num: object = _MISSING,
    ) -> None:
        payload = _first_present(content, text, markdown, body, bytes, data, raw_content, note)
        raw = b"" if payload is _MISSING else _payload_bytes(payload)
        supplied_digest = _first_present(digest, sha256, content_digest, revision_hash, hash)
        resolved_digest = (
            ContentDigest.of(raw) if supplied_digest is _MISSING else _as_digest(supplied_digest)
        )
        resolved_reference = _first_text(
            reference,
            ref,
            revision_id,
            path,
            note_path,
            source,
            origin,
        )
        resolved_status = _first_text(status, plan_status, plan_state, node_status)
        resolved_revision = _optional_int(_first_present(revision, revision_num))
        object.__setattr__(self, "content", raw)
        object.__setattr__(self, "digest", resolved_digest)
        object.__setattr__(
            self,
            "reference",
            resolved_reference or f"sha256:{resolved_digest.value}",
        )
        object.__setattr__(
            self,
            "plan_status",
            resolved_status or _status_from_note(raw),
        )
        object.__setattr__(self, "revision", resolved_revision)

    @property
    def bytes(self) -> bytes:
        return self.content

    @property
    def raw(self) -> bytes:
        return self.content

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="surrogateescape")

    @property
    def markdown(self) -> str:
        return self.text

    @property
    def body(self) -> str:
        return self.text

    @property
    def sha256(self) -> str:
        return self.digest.value

    @property
    def hexdigest(self) -> str:
        return self.digest.value

    @property
    def revision_hash(self) -> str:
        return self.digest.value

    @property
    def hash(self) -> str:
        return self.digest.value

    @property
    def content_digest(self) -> ContentDigest:
        return self.digest

    @property
    def ref(self) -> str:
        return self.reference

    @property
    def revision_id(self) -> str:
        return self.reference

    @property
    def path(self) -> str:
        return self.reference

    @property
    def note_path(self) -> str:
        return self.reference

    @property
    def status(self) -> str:
        return self.plan_status

    @property
    def plan_state(self) -> str:
        return self.plan_status

    @property
    def node_status(self) -> str:
        return self.plan_status

    @property
    def user_text(self) -> str:
        return _note_sections(self.content).user_text

    @property
    def managed_text(self) -> str:
        return _note_sections(self.content).managed_text

    @property
    def managed_body(self) -> str:
        return _note_sections(self.content).managed_body

    @property
    def has_managed_block(self) -> bool:
        sections = _note_sections(self.content)
        return bool(sections.managed_text)


class ReconcileKind(StrEnum):
    """The four outcomes of the I20 decision table."""

    UNCHANGED = "unchanged"
    ACCEPT_LOCAL = "accept_local"
    ACCEPT_REMOTE = "accept_remote"
    CONFLICT = "conflict"

    # Readable aliases for callers that describe the winner rather than the act.
    LOCAL = "accept_local"
    REMOTE = "accept_remote"
    NOOP = "unchanged"


@dataclass(frozen=True, slots=True, init=False)
class ReconcileDecision:
    """The pure result of :func:`reconcile`.

    ``content`` is the selected bytes for a non-conflict decision and ``None``
    for a conflict. A conflict still carries both original ``NoteRevision``
    objects and their two references, so a later writer can persist both
    without losing either side. ``error`` carries ``VAULT_SYNC_CONFLICT`` and
    is also available through :meth:`raise_if_conflict`.
    """

    kind: ReconcileKind
    base: ContentDigest
    local: NoteRevision
    remote: NoteRevision
    content: bytes | None
    error: AconsoleError | None
    references: tuple[str, ...]
    plan_status: str
    status_changed: bool

    def __init__(
        self,
        kind: ReconcileKind | str,
        base: ContentDigest,
        local: NoteRevision,
        remote: NoteRevision,
        *,
        content: bytes | None = None,
        error: AconsoleError | None = None,
        references: tuple[str, ...] = (),
        plan_status: str = "",
        status_changed: bool = False,
    ) -> None:
        resolved_kind = ReconcileKind(kind)
        links = references or (local.reference, remote.reference)
        object.__setattr__(self, "kind", resolved_kind)
        object.__setattr__(self, "base", base)
        object.__setattr__(self, "local", local)
        object.__setattr__(self, "remote", remote)
        object.__setattr__(self, "content", content)
        object.__setattr__(self, "error", error)
        object.__setattr__(self, "references", tuple(links))
        object.__setattr__(self, "plan_status", plan_status)
        object.__setattr__(self, "status_changed", status_changed)

    @property
    def status(self) -> ReconcileKind:
        return self.kind

    @property
    def action(self) -> ReconcileKind:
        return self.kind

    @property
    def outcome(self) -> ReconcileKind:
        return self.kind

    @property
    def unchanged(self) -> bool:
        return self.kind is ReconcileKind.UNCHANGED

    @property
    def conflict(self) -> bool:
        return self.kind is ReconcileKind.CONFLICT

    @property
    def is_conflict(self) -> bool:
        return self.conflict

    @property
    def is_unchanged(self) -> bool:
        return self.unchanged

    @property
    def accepted(self) -> bool:
        return self.kind in (ReconcileKind.ACCEPT_LOCAL, ReconcileKind.ACCEPT_REMOTE)

    @property
    def local_wins(self) -> bool:
        return self.kind is ReconcileKind.ACCEPT_LOCAL

    @property
    def remote_wins(self) -> bool:
        return self.kind is ReconcileKind.ACCEPT_REMOTE

    @property
    def accepted_local(self) -> bool:
        return self.local_wins

    @property
    def accepted_remote(self) -> bool:
        return self.remote_wins

    @property
    def winner(self) -> str | None:
        if self.local_wins:
            return "local"
        if self.remote_wins:
            return "remote"
        if self.unchanged:
            return "both"
        return None

    @property
    def chosen(self) -> NoteRevision | None:
        if self.kind is ReconcileKind.ACCEPT_REMOTE:
            return self.remote
        if self.kind is ReconcileKind.UNCHANGED:
            return self.local
        if self.kind is ReconcileKind.ACCEPT_LOCAL:
            return self.local
        return None

    @property
    def selected(self) -> NoteRevision | None:
        return self.chosen

    @property
    def result(self) -> NoteRevision | None:
        return self.chosen

    @property
    def revisions(self) -> tuple[NoteRevision, NoteRevision]:
        return (self.local, self.remote)

    @property
    def links(self) -> tuple[str, ...]:
        return self.references

    @property
    def conflict_refs(self) -> tuple[str, ...]:
        return self.references

    @property
    def local_ref(self) -> str:
        return self.local.reference

    @property
    def remote_ref(self) -> str:
        return self.remote.reference

    @property
    def base_digest(self) -> ContentDigest:
        return self.base

    @property
    def base_hash(self) -> ContentDigest:
        return self.base

    @property
    def local_digest(self) -> ContentDigest:
        return self.local.digest

    @property
    def local_hash(self) -> ContentDigest:
        return self.local.digest

    @property
    def remote_digest(self) -> ContentDigest:
        return self.remote.digest

    @property
    def remote_hash(self) -> ContentDigest:
        return self.remote.digest

    @property
    def local_content(self) -> bytes:
        return self.local.content

    @property
    def remote_content(self) -> bytes:
        return self.remote.content

    @property
    def accepted_revision(self) -> NoteRevision | None:
        return self.chosen

    @property
    def code(self) -> ErrorCode | None:
        return None if self.error is None else self.error.code

    @property
    def error_code(self) -> ErrorCode | None:
        return self.code

    @property
    def text(self) -> str:
        if self.content is None:
            return ""
        return self.content.decode("utf-8", errors="surrogateescape")

    @property
    def digest(self) -> ContentDigest | None:
        if self.content is None:
            return None
        return ContentDigest.of(self.content)

    @property
    def conflict_document(self) -> bytes:
        """Return both revisions in a deterministic review document.

        The property is diagnostic only. It never replaces either revision and
        is not what :attr:`content` returns on a conflict.
        """
        if not self.conflict:
            return self.content or b""
        local_text = self.local.text
        remote_text = self.remote.text
        document = (
            f"# VAULT_SYNC_CONFLICT\n\n"
            f"base: {self.base.value}\n"
            f"local: {self.local.reference}\n"
            f"remote: {self.remote.reference}\n\n"
            f"<!-- local:start -->\n{local_text}\n<!-- local:end -->\n\n"
            f"<!-- remote:start -->\n{remote_text}\n<!-- remote:end -->\n"
        )
        return document.encode("utf-8")

    def raise_if_conflict(self) -> None:
        """Raise the stored ``VAULT_SYNC_CONFLICT`` error, if any."""
        if self.error is not None:
            raise self.error

    def raise_for_conflict(self) -> None:
        """Alias for :meth:`raise_if_conflict`."""
        self.raise_if_conflict()


def reconcile(
    base: object,
    local: object,
    remote: object,
) -> ReconcileDecision:
    """Compare two note revisions against their common base.

    The comparison uses the revision digests, so callers can pass the database
    head hash directly. For convenience, raw bytes/strings and note-like
    objects are normalized into :class:`NoteRevision` values.
    """
    base_digest = _as_digest(base)
    local_revision = _as_revision(local, "local")
    remote_revision = _as_revision(remote, "remote")
    plan_status = _authoritative_status(local_revision, remote_revision)
    status_changed = _status_signature(local_revision) != _status_signature(remote_revision)

    if local_revision.digest == remote_revision.digest:
        return ReconcileDecision(
            ReconcileKind.UNCHANGED,
            base_digest,
            local_revision,
            remote_revision,
            content=local_revision.content,
            plan_status=plan_status,
            status_changed=status_changed,
        )

    if remote_revision.digest == base_digest:
        return ReconcileDecision(
            ReconcileKind.ACCEPT_LOCAL,
            base_digest,
            local_revision,
            remote_revision,
            content=local_revision.content,
            plan_status=plan_status,
            status_changed=status_changed,
        )

    if local_revision.digest == base_digest:
        return ReconcileDecision(
            ReconcileKind.ACCEPT_REMOTE,
            base_digest,
            local_revision,
            remote_revision,
            content=remote_revision.content,
            plan_status=plan_status,
            status_changed=status_changed,
        )

    error = _sync_conflict(base_digest, local_revision, remote_revision)
    return ReconcileDecision(
        ReconcileKind.CONFLICT,
        base_digest,
        local_revision,
        remote_revision,
        content=None,
        error=error,
        references=(local_revision.reference, remote_revision.reference),
        plan_status=plan_status,
        status_changed=status_changed,
    )


def reconcile_or_raise(
    base: object,
    local: object,
    remote: object,
) -> ReconcileDecision:
    """Return the decision, raising ``VAULT_SYNC_CONFLICT`` on a conflict."""
    decision = reconcile(base, local, remote)
    decision.raise_if_conflict()
    return decision


@dataclass(frozen=True, slots=True)
class _NoteSections:
    user_text: str
    managed_text: str
    managed_body: str


def _note_sections(content: bytes) -> _NoteSections:
    text = content.decode("utf-8", errors="surrogateescape")
    user: list[str] = []
    managed: list[str] = []
    managed_body: list[str] = []
    in_managed = False
    fence: tuple[str, int] | None = None

    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        fence = _update_fence(stripped, fence)
        inside_fence = fence is not None
        if not inside_fence and stripped == MANAGED_START:
            in_managed = True
            managed.append(line)
            continue
        if not inside_fence and in_managed and stripped == MANAGED_END:
            in_managed = False
            managed.append(line)
            continue
        if in_managed:
            managed.append(line)
            managed_body.append(line)
        else:
            user.append(line)

    return _NoteSections(
        user_text="".join(user),
        managed_text="".join(managed),
        managed_body="".join(managed_body),
    )


def _update_fence(line: str, current: tuple[str, int] | None) -> tuple[str, int] | None:
    if not line:
        return current
    marker = line[0]
    if marker not in ("`", "~"):
        return current
    run = len(line) - len(line.lstrip(marker))
    if run < 3:
        return current
    if current is None:
        return (marker, run)
    expected, length = current
    if marker == expected and run >= length and not line[run:].strip():
        return None
    return current


def _status_from_note(content: bytes) -> str:
    text = content.decode("utf-8", errors="surrogateescape")
    lines = text.splitlines()
    frontmatter = _frontmatter_lines(lines)
    for line in frontmatter:
        value = _status_line(line)
        if value:
            return value
    sections = _note_sections(content)
    for line in sections.managed_body.splitlines():
        value = _status_line(line)
        if value:
            return value
    return ""


def _frontmatter_lines(lines: list[str]) -> tuple[str, ...]:
    if not lines or lines[0].strip() != "---":
        return ()
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return tuple(lines[1:index])
    return ()


def _status_line(line: str) -> str:
    key, separator, raw = line.partition(":")
    if not separator:
        return ""
    if key.strip().casefold() not in _STATUS_KEYS:
        return ""
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        value = value[1:-1]
    return value


def _sync_conflict(
    base: ContentDigest,
    local: NoteRevision,
    remote: NoteRevision,
) -> AconsoleError:
    references = (local.reference, remote.reference)
    return AconsoleError(
        code=ErrorCode.VAULT_SYNC_CONFLICT,
        category=ErrorCategory.DOMAIN,
        message=(
            "Vault note changed in both places: "
            f"local {local.reference!r}, remote {remote.reference!r}"
        ),
        hint="Keep both revisions and resolve the note conflict before exporting again",
        details={
            "base": base.value,
            "base_digest": base.value,
            "local": local.reference,
            "remote": remote.reference,
            "local_ref": local.reference,
            "remote_ref": remote.reference,
            "local_digest": local.digest.value,
            "remote_digest": remote.digest.value,
            "references": references,
            "refs": references,
            "links": references,
        },
    )


def _as_digest(value: object) -> ContentDigest:
    if isinstance(value, ContentDigest):
        return value
    if isinstance(value, NoteRevision):
        return value.digest
    if isinstance(value, str):
        return ContentDigest(value)
    if isinstance(value, bytes):
        return ContentDigest(value)
    if isinstance(value, bytearray):
        return ContentDigest(bytes(value))
    if isinstance(value, memoryview):
        return ContentDigest(value.tobytes())
    candidate = _attribute(value, "digest")
    if candidate is _MISSING or candidate is None or candidate == "":
        candidate = _attribute(value, "sha256")
    if candidate is _MISSING or candidate is None or candidate == "":
        candidate = _attribute(value, "hexdigest")
    if candidate is _MISSING or candidate is None or candidate == "":
        raise _invalid("base digest is required", check="digest")
    return _as_digest(candidate)


def _as_revision(value: object, fallback: str) -> NoteRevision:
    if isinstance(value, NoteRevision):
        return value
    if isinstance(value, str):
        return NoteRevision(value, reference=fallback)
    if isinstance(value, bytes):
        return NoteRevision(value, reference=fallback)
    if isinstance(value, bytearray):
        return NoteRevision(bytes(value), reference=fallback)
    if isinstance(value, memoryview):
        return NoteRevision(value.tobytes(), reference=fallback)
    if _is_mapping(value):
        return NoteRevision(
            content=_mapping_value(value, "content"),
            text=_mapping_value(value, "text"),
            markdown=_mapping_value(value, "markdown"),
            body=_mapping_value(value, "body"),
            bytes=_mapping_value(value, "bytes"),
            data=_mapping_value(value, "data"),
            digest=_mapping_value(value, "digest"),
            sha256=_mapping_value(value, "sha256"),
            content_digest=_mapping_value(value, "content_digest"),
            reference=_mapping_value(value, "reference"),
            ref=_mapping_value(value, "ref"),
            revision_id=_mapping_value(value, "revision_id"),
            path=_mapping_value(value, "path"),
            note_path=_mapping_value(value, "note_path"),
            status=_mapping_value(value, "status"),
            plan_status=_mapping_value(value, "plan_status"),
            node_status=_mapping_value(value, "node_status"),
            revision=_mapping_value(value, "revision"),
            revision_num=_mapping_value(value, "revision_num"),
        )
    payload = _attribute(value, "content")
    if payload is _MISSING:
        payload = _attribute(value, "markdown_content")
    if payload is _MISSING:
        payload = _attribute(value, "text")
    if payload is _MISSING:
        payload = _attribute(value, "body")
    if payload is _MISSING:
        raise _invalid("note revision has no content", check="note_revision")
    return NoteRevision(
        content=payload,
        digest=_attribute(value, "digest"),
        sha256=_attribute(value, "sha256"),
        content_digest=_attribute(value, "content_digest"),
        reference=_attribute(value, "reference"),
        ref=_attribute(value, "ref"),
        revision_id=_attribute(value, "revision_id"),
        path=_attribute(value, "path"),
        note_path=_attribute(value, "note_path"),
        status=_attribute(value, "status"),
        plan_status=_attribute(value, "plan_status"),
        node_status=_attribute(value, "node_status"),
        revision=_attribute(value, "revision"),
        revision_num=_attribute(value, "revision_num"),
    )


def _authoritative_status(local: NoteRevision, remote: NoteRevision) -> str:
    return remote.plan_status or local.plan_status


def _status_signature(revision: NoteRevision) -> str:
    return revision.plan_status.casefold()


def _payload_bytes(value: object) -> bytes:
    if isinstance(value, NoteRevision):
        return value.content
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, ContentDigest):
        return value.value.encode("ascii")
    payload = _attribute(value, "content")
    if payload is _MISSING:
        payload = _attribute(value, "markdown_content")
    if payload is _MISSING:
        payload = _attribute(value, "text")
    if payload is _MISSING:
        raise _invalid("content must be bytes or text", check="content")
    if payload is value:
        raise _invalid("content must be bytes or text", check="content")
    return _payload_bytes(payload)


def _digest_text(value: object) -> str:
    if isinstance(value, ContentDigest):
        return value.value
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bytes):
        raw = value
    elif isinstance(value, bytearray):
        raw = bytes(value)
    elif isinstance(value, memoryview):
        raw = value.tobytes()
    else:
        raise _invalid("digest must be text or bytes", check="digest")
    if raw:
        if len(raw) == 32:
            return raw.hex()
        try:
            text = raw.decode("ascii")
        except UnicodeDecodeError:
            return hashlib.sha256(raw).hexdigest()
        if len(raw) == 64 and all(char in "0123456789abcdefABCDEF" for char in text):
            return text.lower()
        return text.strip()
    raise _invalid("digest must be text or bytes", check="digest")


def _first_present(*values: object) -> object:
    for value in values:
        if value is not _MISSING and value is not None and value != "":
            return value
    return _MISSING


def _first_text(*values: object) -> str:
    for value in values:
        if value is _MISSING or value is None or value == "":
            continue
        if isinstance(value, str):
            return value
    return ""


def _optional_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _attribute(value: object, name: str) -> object:
    try:
        result: object = object.__getattribute__(value, name)  # pyright: ignore[reportAny]
    except AttributeError:
        return _MISSING
    return result


def _is_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _mapping_value(mapping: Mapping[object, object], key: str) -> object:
    return mapping.get(key, _MISSING)


def _invalid(message: str, *, check: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )
