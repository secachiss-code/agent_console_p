"""Replace one vault note only when the expected bytes are still on disk (I25).

The daemon owns a per-path lock for its own writers. Under that lock the writer
reads the current note, compares its digest with the caller's expected digest,
writes the replacement to a unique sibling temporary file, fsyncs it, and
rechecks the target digest and identity immediately before the atomic rename.
A no-op keeps the original inode and mtime untouched.

A third-party editor never takes the daemon lock, so the final compare narrows
the race but cannot be an atomic cross-process compare-and-swap. When the note
changes before that compare the writer returns ``VAULT_SYNC_CONFLICT`` and the
user's bytes stay on disk. The temporary file is always removed in ``finally``.
"""

from __future__ import annotations

import os
import stat
import tempfile
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import override

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.vault.vault_reconciler import ContentDigest

__all__ = [
    "WriteKind",
    "WriteOutcome",
    "WriteOutcomeKind",
    "WriteStatus",
    "path_lock",
    "replace_from_unique_sibling",
    "replace_note",
    "replace_note_or_raise",
]

_TEMP_SUFFIX = ".aconsole.tmp"
_READ_CHUNK = 1024 * 1024
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


class WriteKind(StrEnum):
    """The three outcomes of one guarded note write."""

    UNCHANGED = "unchanged"
    REPLACED = "replaced"
    CONFLICT = "conflict"

    # Readable aliases for callers that describe the result rather than the act.
    NOOP = "unchanged"
    IDENTICAL = "unchanged"
    WRITTEN = "replaced"


WriteStatus = WriteKind
WriteOutcomeKind = WriteKind


@dataclass(frozen=True, slots=True)
class _FileSnapshot:
    content: bytes
    digest: ContentDigest
    device: int
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: int
    mode: int

    @property
    def identity(self) -> tuple[int, int, int, int, int, int]:
        return (
            self.device,
            self.inode,
            self.size,
            self.mtime_ns,
            self.ctime_ns,
            self.mode,
        )


@dataclass(frozen=True, slots=True, init=False)
class WriteOutcome:
    """The result of :func:`replace_note`.

    ``content`` is the replacement bytes for ``replaced``, the unchanged note
    for ``unchanged``, and the external bytes still on disk for ``conflict``.
    A conflict carries ``VAULT_SYNC_CONFLICT`` and leaves the target untouched.
    """

    kind: WriteKind
    path: Path
    expected: ContentDigest
    actual: ContentDigest | None
    content: bytes
    error: AconsoleError | None
    mtime_ns: int | None
    previous_mtime_ns: int | None

    def __init__(
        self,
        kind: WriteKind | str,
        path: Path | str,
        expected: ContentDigest | str | bytes,
        *,
        actual: ContentDigest | str | bytes | None = None,
        content: bytes = b"",
        error: AconsoleError | None = None,
        mtime_ns: int | None = None,
        previous_mtime_ns: int | None = None,
    ) -> None:
        object.__setattr__(self, "kind", WriteKind(kind))
        object.__setattr__(self, "path", Path(path))
        object.__setattr__(self, "expected", _as_digest(expected))
        object.__setattr__(
            self,
            "actual",
            None if actual is None else _as_digest(actual),
        )
        object.__setattr__(self, "content", bytes(content))
        object.__setattr__(self, "error", error)
        object.__setattr__(self, "mtime_ns", mtime_ns)
        object.__setattr__(self, "previous_mtime_ns", previous_mtime_ns)

    @property
    def status(self) -> WriteKind:
        return self.kind

    @property
    def outcome(self) -> WriteKind:
        return self.kind

    @property
    def changed(self) -> bool:
        return self.kind is WriteKind.REPLACED

    @property
    def replaced(self) -> bool:
        return self.changed

    @property
    def written(self) -> bool:
        return self.changed

    @property
    def unchanged(self) -> bool:
        return self.kind is WriteKind.UNCHANGED

    @property
    def noop(self) -> bool:
        return self.unchanged

    @property
    def identical(self) -> bool:
        return self.unchanged

    @property
    def conflict(self) -> bool:
        return self.kind is WriteKind.CONFLICT

    @property
    def is_conflict(self) -> bool:
        return self.conflict

    @property
    def failed(self) -> bool:
        return self.error is not None

    @property
    def code(self) -> ErrorCode | None:
        return None if self.error is None else self.error.code

    @property
    def error_code(self) -> ErrorCode | None:
        return self.code

    @property
    def expected_digest(self) -> ContentDigest:
        return self.expected

    @property
    def expected_hash(self) -> ContentDigest:
        return self.expected

    @property
    def actual_digest(self) -> ContentDigest | None:
        return self.actual

    @property
    def actual_hash(self) -> ContentDigest | None:
        return self.actual

    @property
    def current_digest(self) -> ContentDigest | None:
        return self.actual

    @property
    def digest(self) -> ContentDigest | None:
        return self.actual

    @property
    def result_digest(self) -> ContentDigest | None:
        return self.actual

    @property
    def path_text(self) -> str:
        return str(self.path)

    @property
    def bytes(self) -> bytes:
        return self.content

    @property
    def external_content(self) -> bytes:
        return self.content

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="surrogateescape")

    def raise_if_conflict(self) -> None:
        """Raise the stored ``VAULT_SYNC_CONFLICT`` error, if any."""
        if self.error is not None:
            raise self.error

    def raise_for_conflict(self) -> None:
        """Alias for :meth:`raise_if_conflict`."""
        self.raise_if_conflict()

    @override
    def __str__(self) -> str:
        return f"{self.kind.value} {self.path}"


def replace_note(
    path: Path | str,
    expected: ContentDigest,
    content: bytes,
    *,
    raise_on_conflict: bool = False,
) -> WriteOutcome:
    """Replace one note when its current digest equals ``expected``.

    ``expected`` is the digest the caller read before producing ``content``.
    The daemon lock is keyed by the canonical path, so concurrent writers of
    this adapter serialize their compare and rename. If the bytes already equal
    ``content`` the file is not touched, preserving its mtime and inode.
    """
    target = Path(path)
    expected_digest = _as_digest(expected)
    replacement = _as_bytes(content)

    with path_lock(target):
        outcome = _replace_locked(target, expected_digest, replacement)
    if outcome.kind is WriteKind.REPLACED:
        _remember_export(target, outcome.actual)
    if raise_on_conflict:
        outcome.raise_if_conflict()
    return outcome


def _replace_locked(
    target: Path,
    expected: ContentDigest,
    replacement: bytes,
) -> WriteOutcome:
    current = _read_snapshot(target)
    if current is None:
        return _conflict_outcome(target, expected, current, "missing")
    reason = _conflict_reason(current, expected)
    if reason is not None:
        return _conflict_outcome(target, expected, current, reason)

    if current.content == replacement:
        return WriteOutcome(
            WriteKind.UNCHANGED,
            target,
            expected,
            actual=current.digest,
            content=current.content,
            mtime_ns=current.mtime_ns,
            previous_mtime_ns=current.mtime_ns,
        )

    temp = _write_temp_sibling(target, replacement, current.mode)
    try:
        latest = _read_snapshot(target)
        if latest is None:
            return _conflict_outcome(target, expected, latest, "missing")
        reason = _conflict_reason(latest, expected, initial=current)
        if reason is not None:
            return _conflict_outcome(target, expected, latest, reason)

        os.replace(temp, target)
        _fsync_directory(target.parent)
        after = _read_snapshot(target)
        digest = ContentDigest.of(replacement)
        return WriteOutcome(
            WriteKind.REPLACED,
            target,
            expected,
            actual=digest,
            content=replacement,
            mtime_ns=None if after is None else after.mtime_ns,
            previous_mtime_ns=current.mtime_ns,
        )
    finally:
        _unlink_quiet(temp)


def replace_note_or_raise(
    path: Path | str,
    expected: ContentDigest,
    content: bytes,
) -> WriteOutcome:
    """Return the outcome, raising ``VAULT_SYNC_CONFLICT`` on a conflict."""
    return replace_note(path, expected, content, raise_on_conflict=True)


def replace_from_unique_sibling(
    target: Path | str,
    replacement_bytes: bytes,
) -> None:
    """Atomically replace ``target`` from a unique sibling temporary file.

    The helper performs no compare-and-swap. Callers that need the I25 contract
    use :func:`replace_note`, which checks the digest under the path lock and
    rechecks it immediately before the rename. This low-level form is useful
    when the identity check has already been made by the caller.
    """
    path = Path(target)
    replacement = _as_bytes(replacement_bytes)
    current = _read_snapshot(path)
    mode = 0o644 if current is None else current.mode
    temp = _write_temp_sibling(path, replacement, mode)
    try:
        os.replace(temp, path)
        _fsync_directory(path.parent)
    finally:
        _unlink_quiet(temp)
    _remember_export(path, ContentDigest.of(replacement))


@contextmanager
def path_lock(path: Path | str) -> Generator[None]:
    """Hold the daemon writer lock for one canonical target path."""
    key = _lock_key(path)
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
    with lock:
        yield


def _lock_key(path: Path | str) -> str:
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def _conflict_reason(
    current: _FileSnapshot | None,
    expected: ContentDigest,
    *,
    initial: _FileSnapshot | None = None,
) -> str | None:
    if current is None:
        return "missing"
    if current.digest != expected:
        return "digest"
    if initial is not None and current.identity != initial.identity:
        return "identity"
    return None


def _conflict_outcome(
    target: Path,
    expected: ContentDigest,
    current: _FileSnapshot | None,
    reason: str,
) -> WriteOutcome:
    actual = None if current is None else current.digest
    return WriteOutcome(
        WriteKind.CONFLICT,
        target,
        expected,
        actual=actual,
        content=b"" if current is None else current.content,
        error=_sync_conflict(target, expected, actual, reason),
        mtime_ns=None if current is None else current.mtime_ns,
        previous_mtime_ns=None,
    )


def _sync_conflict(
    target: Path,
    expected: ContentDigest,
    actual: ContentDigest | None,
    reason: str,
) -> AconsoleError:
    actual_value = None if actual is None else actual.value
    return AconsoleError(
        code=ErrorCode.VAULT_SYNC_CONFLICT,
        category=ErrorCategory.DOMAIN,
        message=f"Vault note changed before replacement: {target}",
        hint="Keep the current note bytes and reconcile the parallel edit before exporting again",
        details={
            "check": reason,
            "path": str(target),
            "expected": expected.value,
            "expected_digest": expected.value,
            "actual": actual_value,
            "actual_digest": actual_value,
        },
    )


def _read_snapshot(path: Path) -> _FileSnapshot | None:
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError, NotADirectoryError:
        return None
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            return None
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, _READ_CHUNK)
            if not chunk:
                break
            chunks.append(chunk)
        after = os.fstat(fd)
        content = b"".join(chunks)
        snapshot = _snapshot(content, after)
        if _identity(before) != snapshot.identity:
            return None
        return snapshot if _path_matches(path, snapshot) else None
    except OSError:
        return None
    finally:
        os.close(fd)


def _snapshot(content: bytes, stat_result: os.stat_result) -> _FileSnapshot:
    return _FileSnapshot(
        content=content,
        digest=ContentDigest.of(content),
        device=stat_result.st_dev,
        inode=stat_result.st_ino,
        size=stat_result.st_size,
        mtime_ns=stat_result.st_mtime_ns,
        ctime_ns=stat_result.st_ctime_ns,
        mode=stat.S_IMODE(stat_result.st_mode),
    )


def _identity(stat_result: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return (
        stat_result.st_dev,
        stat_result.st_ino,
        stat_result.st_size,
        stat_result.st_mtime_ns,
        stat_result.st_ctime_ns,
        stat.S_IMODE(stat_result.st_mode),
    )


def _path_matches(path: Path, snapshot: _FileSnapshot) -> bool:
    try:
        current = os.stat(path)
    except OSError:
        return False
    return (current.st_dev, current.st_ino) == (snapshot.device, snapshot.inode)


def _write_temp_sibling(target: Path, payload: bytes, mode: int) -> Path:
    parent = target.parent
    raw_fd, raw_path = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=_TEMP_SUFFIX,
        dir=parent,
    )
    temp = Path(raw_path)
    try:
        with os.fdopen(raw_fd, "wb") as stream:
            _ = stream.write(payload)
            stream.flush()
            os.fchmod(stream.fileno(), stat.S_IMODE(mode))
            os.fsync(stream.fileno())
        return temp
    except BaseException:
        _unlink_quiet(temp)
        raise


def _fsync_directory(directory: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(directory, flags)
    except OSError:
        return
    try:
        _ = os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        return
    except OSError:
        return


def _remember_export(path: Path, digest: ContentDigest | None) -> None:
    """Tell I21 which bytes this adapter has just written."""
    if digest is None:
        return
    from infrastructure.vault.vault_watcher import remember_export

    _ = remember_export(path, digest)


def _as_digest(value: object) -> ContentDigest:
    if isinstance(value, ContentDigest):
        return value
    if isinstance(value, str):
        return ContentDigest(value)
    if isinstance(value, bytes):
        return ContentDigest(value)
    if isinstance(value, bytearray):
        return ContentDigest(bytes(value))
    if isinstance(value, memoryview):
        return ContentDigest(value.tobytes())
    for name in ("value", "digest", "sha256", "hexdigest"):
        candidate = _attribute(value, name)
        if candidate is not _MISSING and not isinstance(candidate, type(value)):
            return _as_digest(candidate)
    raise _invalid("content digest is required", check="digest")


def _as_bytes(value: object) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, str):
        return value.encode("utf-8")
    raise _invalid("note content must be bytes or text", check="content")


_MISSING = object()


def _attribute(value: object, name: str) -> object:
    try:
        result: object = object.__getattribute__(value, name)  # pyright: ignore[reportAny]
    except AttributeError:
        return _MISSING
    return result


def _invalid(message: str, *, check: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )
