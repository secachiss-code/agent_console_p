"""S10: plan and apply a checkpoint restore inside one worktree.

S09 holds the writer lock while this adapter reads checkpoint A and the
current tree B, then applies the verified plan. The user index, ``HEAD``,
and ordinary refs are never used as a restore target. The safety snapshot
is created through S04 before any file is written.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from application.use_cases.restore_checkpoint import (
    PreparedRestore,
    Preview,
    Stamp,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.git.checkpoint_engine import CheckpointEngine
from infrastructure.git.worktree_git import WorktreeGit, fail_git, require_oid

type _Kind = Literal["file", "symlink"]

_CHECKPOINT_PREFIX = "refs/aconsole/checkpoints/"
_LOCK = (".aconsole", "lock")
_GIT = ".git"
_REGULAR = 0o100644
_EXECUTABLE = 0o100755
_SYMLINK = 0o120000
_ALLOWED_MODES = frozenset({_REGULAR, _EXECUTABLE, _SYMLINK})
_DIRECTORY_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_CLOEXEC", 0)
    | getattr(os, "O_NOFOLLOW", 0)
)
_FILE_FLAGS = (
    os.O_WRONLY
    | os.O_CREAT
    | os.O_EXCL
    | getattr(os, "O_CLOEXEC", 0)
    | getattr(os, "O_NOFOLLOW", 0)
)


@dataclass(frozen=True, slots=True)
class PlanEntry:
    kind: _Kind
    mode: int
    digest: str
    content: bytes = b""


@dataclass(frozen=True, slots=True)
class RestorePlan(PreparedRestore):
    """Immutable S10 plan returned to S09 and rechecked just before writing."""

    checkpoint_ref: str
    checkpoint_oid: str
    target_digest: str
    remove: tuple[str, ...]
    write: tuple[tuple[str, PlanEntry], ...]


class CheckpointRestoreAdapter:
    """One locked worktree that can prepare, back up, and apply a restore."""

    def __init__(
        self,
        worktree: Path,
        *,
        engine: CheckpointEngine | None = None,
        scope: tuple[str, ...] | None = None,
    ) -> None:
        root = Path(worktree).resolve()
        if not root.is_dir():
            fail_git("Restore worktree is not a directory")
        self._root: Path = root
        self._engine: CheckpointEngine = CheckpointEngine() if engine is None else engine
        self._git: WorktreeGit = WorktreeGit(root)
        self._scope: tuple[str, ...] | None = _scope(scope) if scope is not None else None
        self._plans: dict[str, RestorePlan] = {}

    def stamp(self) -> Stamp:
        """Return ``head_oid``, user-index digest, and scoped worktree digest."""
        return self._read_stamp()

    def current_stamp(self) -> Stamp:
        return self._read_stamp()

    async def prepare(self, preview: Preview) -> RestorePlan:
        """Read checkpoint A and current B without writing the worktree."""
        _require_supported()
        oid = self._resolve_checkpoint(preview)
        target = _filter_scope(self._read_tree(oid), self._scope)
        current = _filter_scope(self._scan_current(), self._scope)
        writes = tuple(
            sorted(
                (
                    path,
                    entry,
                )
                for path, entry in target.items()
                if not _same(path, entry, current.get(path))
            )
        )
        removals = tuple(
            sorted(
                (
                    path
                    for path, entry in current.items()
                    if path not in target or target[path].kind != entry.kind
                ),
                key=lambda path: (-path.count("/"), path),
            )
        )
        expected = self._read_stamp()
        target_digest = _tree_digest(target)
        digest = _plan_digest(
            preview,
            expected,
            target_digest,
            removals,
            writes,
        )
        plan = RestorePlan(
            plan_digest=digest,
            expected=expected,
            checkpoint_ref=preview.checkpoint_ref,
            checkpoint_oid=oid,
            target_digest=target_digest,
            remove=removals,
            write=writes,
        )
        self._plans[digest] = plan
        return plan

    async def backup(self, expected: Stamp) -> str:
        """Create the S04 safety snapshot and return its durable ref."""
        del expected
        snapshot = self._engine.create_shadow_checkpoint(self._root)
        return snapshot.ref

    async def apply_verified(
        self,
        plan: PreparedRestore,
        *,
        expected: Stamp | None = None,
    ) -> None:
        """Recheck the stamp, apply only planned paths, then verify the result."""
        _require_supported()
        concrete = self._plans.get(plan.plan_digest)
        if (
            concrete is None
            or concrete.plan_digest != plan.plan_digest
            or concrete.expected != plan.expected
        ):
            raise AconsoleError(
                code=ErrorCode.MERGE_PREVIEW_STALE,
                category=ErrorCategory.VALIDATION,
                message="Restore plan was not prepared by this worktree",
            )
        if expected is not None and concrete.expected != expected:
            raise AconsoleError(
                code=ErrorCode.MERGE_PREVIEW_STALE,
                category=ErrorCategory.VALIDATION,
                message="Restore plan no longer matches the expected stamp",
            )
        preview = _preview_for(concrete)
        if self._resolve_checkpoint(preview) != concrete.checkpoint_oid:
            _stale("Restore checkpoint changed after preview")
        if self._read_stamp() != concrete.expected:
            _stale("Worktree changed immediately before restore")
        root_fd = _open_worktree(self._root)
        try:
            for path, _ in concrete.write:
                _check_parents(root_fd, _parts(path)[:-1])
            for path in concrete.remove:
                _remove(root_fd, path)
            for path, entry in concrete.write:
                _write(root_fd, path, entry)
        finally:
            os.close(root_fd)
        after = self._read_stamp()
        if after.head_oid != concrete.expected.head_oid:
            fail_git("Restore changed HEAD")
        if after.index_digest != concrete.expected.index_digest:
            fail_git("Restore changed the user index")
        if after.worktree_digest != concrete.target_digest:
            fail_git("Restore did not produce the checkpoint tree")
        _ = self._plans.pop(concrete.plan_digest, None)

    def _resolve_checkpoint(self, preview: Preview) -> str:
        ref = preview.checkpoint_ref
        if not ref.startswith(_CHECKPOINT_PREFIX) or ".." in ref.split("/"):
            _stale("Restore checkpoint ref is outside the checkpoint namespace")
        probe = self._git.run(
            "rev-parse",
            "--verify",
            f"{ref}^{{commit}}",
            check=False,
        )
        if probe.returncode != 0:
            _stale("Restore checkpoint ref no longer resolves")
        oid = require_oid(probe.stdout)
        if oid != preview.checkpoint_oid:
            _stale("Restore checkpoint OID changed after preview")
        return oid

    def _read_tree(self, oid: str) -> dict[str, PlanEntry]:
        raw = self._git.run("ls-tree", "-r", "-z", "--full-tree", oid).raw
        entries: dict[str, PlanEntry] = {}
        for record in raw.split(b"\0"):
            if not record:
                continue
            header, separator, raw_path = record.partition(b"\t")
            if not separator:
                fail_git("Git returned an unusable tree entry")
            fields = header.split(b" ")
            if len(fields) != 3:
                fail_git("Git returned an unusable tree entry")
            mode_text, kind_text, blob_text = fields
            if kind_text != b"blob":
                fail_git("Restore checkpoint contains a non-blob entry")
            try:
                mode = int(mode_text, 8)
                path = _relative(raw_path.decode("utf-8"))
                blob = blob_text.decode("ascii")
            except (UnicodeError, ValueError):
                fail_git("Git returned an unusable tree entry")
            if mode not in _ALLOWED_MODES:
                fail_git("Restore checkpoint contains an unsupported file mode")
            if _excluded(path):
                continue
            content = self._git.run("cat-file", "blob", blob).raw
            entries[path] = PlanEntry(
                kind="symlink" if mode == _SYMLINK else "file",
                mode=mode,
                digest=_sha(content),
                content=content,
            )
        return entries

    def _scan_current(self) -> dict[str, PlanEntry]:
        entries: dict[str, PlanEntry] = {}
        _scan(self._root, (), entries)
        return entries

    def _read_stamp(self) -> Stamp:
        probe = self._git.run("rev-parse", "--verify", "--quiet", "HEAD", check=False)
        head = None if probe.returncode != 0 else require_oid(probe.stdout)
        index = Path(
            self._git.run(
                "rev-parse", "--path-format=absolute", "--git-path", "index"
            ).stdout.strip()
        ).resolve()
        payload = index.read_bytes() if index.is_file() else b""
        current = _filter_scope(self._scan_current(), self._scope)
        return Stamp(
            head_oid=head,
            index_digest=_sha(payload),
            worktree_digest=_tree_digest(current),
        )


def _scan(
    root: Path,
    relative: tuple[str, ...],
    entries: dict[str, PlanEntry],
) -> None:
    directory = root.joinpath(*relative)
    try:
        with os.scandir(directory) as iterator:
            children = list(iterator)
    except OSError as exc:
        fail_git(f"Restore could not read the worktree: {exc}")
    for child in children:
        name = child.name
        parts = (*relative, name)
        path = "/".join(parts)
        if not relative and name == _GIT:
            continue
        if parts == _LOCK:
            continue
        try:
            if child.is_symlink():
                target = os.readlink(child.path)
                content = os.fsencode(target)
                entries[path] = PlanEntry(
                    kind="symlink",
                    mode=_SYMLINK,
                    digest=_sha(content),
                    content=content,
                )
            elif child.is_dir(follow_symlinks=False):
                _scan(root, parts, entries)
            elif child.is_file(follow_symlinks=False):
                content = Path(child.path).read_bytes()
                executable = bool(child.stat(follow_symlinks=False).st_mode & 0o111)
                entries[path] = PlanEntry(
                    kind="file",
                    mode=_EXECUTABLE if executable else _REGULAR,
                    digest=_sha(content),
                    content=content,
                )
        except OSError as exc:
            fail_git(f"Restore could not read '{path}': {exc}")


def _require_supported() -> None:
    required = (
        os.open,
        os.mkdir,
        os.unlink,
        os.rmdir,
        os.stat,
        os.rename,
        os.symlink,
    )
    missing = [item.__name__ for item in required if item not in os.supports_dir_fd]
    if (
        missing
        or not hasattr(os, "O_DIRECTORY")
        or not hasattr(os, "O_NOFOLLOW")
    ):
        raise AconsoleError(
            code=ErrorCode.POLICY_UNSUPPORTED,
            category=ErrorCategory.INFRA,
            message=(
                "Restore requires descriptor-relative filesystem operations "
                f"(missing: {', '.join(missing) or 'O_DIRECTORY/O_NOFOLLOW'})"
            ),
        )


def _open_worktree(root: Path) -> int:
    try:
        return os.open(root, _DIRECTORY_FLAGS)
    except OSError as exc:
        fail_git(f"Restore could not open the worktree: {exc}")


def _open_dirs(
    root_fd: int,
    components: tuple[str, ...],
    *,
    create: bool,
) -> tuple[int, list[int]]:
    opened: list[int] = []
    current = root_fd
    try:
        for component in components:
            try:
                child = os.open(
                    component,
                    _DIRECTORY_FLAGS,
                    0o755,
                    dir_fd=current,
                )
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(component, 0o755, dir_fd=current)
                except FileExistsError:
                    pass
                except OSError as exc:
                    fail_git(f"Restore could not create a directory: {exc}")
                try:
                    child = os.open(
                        component,
                        _DIRECTORY_FLAGS,
                        0o755,
                        dir_fd=current,
                    )
                except OSError as exc:
                    fail_git(f"Restore could not open a parent directory: {exc}")
            except OSError:
                fail_git("Restore parent is a link or a non-directory")
            opened.append(child)
            current = child
        return current, opened
    except BaseException:
        _close(opened)
        raise


def _check_parents(root_fd: int, components: tuple[str, ...]) -> None:
    for split in range(1, len(components) + 1):
        try:
            _, opened = _open_dirs(root_fd, components[:split], create=False)
        except FileNotFoundError:
            return
        else:
            _close(opened)


def _remove(root_fd: int, path: str) -> None:
    parts = _parts(path)
    try:
        parent, opened = _open_dirs(root_fd, parts[:-1], create=False)
    except FileNotFoundError:
        return
    try:
        leaf = parts[-1]
        try:
            mode = os.stat(leaf, dir_fd=parent, follow_symlinks=False).st_mode
        except FileNotFoundError:
            return
        except OSError as exc:
            fail_git(f"Restore could not inspect '{path}': {exc}")
        try:
            if stat.S_ISDIR(mode) and not stat.S_ISLNK(mode):
                os.rmdir(leaf, dir_fd=parent)
            else:
                os.unlink(leaf, dir_fd=parent)
        except OSError as exc:
            fail_git(f"Restore could not remove '{path}': {exc}")
    finally:
        _close(opened)
    _prune_empty(root_fd, parts[:-1])


def _write(root_fd: int, path: str, entry: PlanEntry) -> None:
    parts = _parts(path)
    temporary = f".aconsole-restore-{uuid.uuid7().hex}.tmp"
    parent, opened = _open_dirs(root_fd, parts[:-1], create=True)
    try:
        leaf = parts[-1]
        try:
            mode = os.stat(leaf, dir_fd=parent, follow_symlinks=False).st_mode
        except FileNotFoundError:
            pass
        except OSError as exc:
            fail_git(f"Restore could not inspect '{path}': {exc}")
        else:
            if stat.S_ISDIR(mode) and not stat.S_ISLNK(mode):
                try:
                    os.rmdir(leaf, dir_fd=parent)
                except OSError as exc:
                    fail_git(
                        f"Restore found a non-empty directory at '{path}': {exc}"
                    )
        try:
            if entry.kind == "symlink":
                os.symlink(
                    os.fsdecode(entry.content),
                    temporary,
                    dir_fd=parent,
                )
            else:
                descriptor = os.open(
                    temporary,
                    _FILE_FLAGS,
                    0o600,
                    dir_fd=parent,
                )
                try:
                    remaining = memoryview(entry.content)
                    while remaining:
                        written = os.write(descriptor, remaining)
                        remaining = remaining[written:]
                    os.fchmod(
                        descriptor,
                        0o755 if entry.mode == _EXECUTABLE else 0o644,
                    )
                finally:
                    os.close(descriptor)
            os.rename(
                temporary,
                leaf,
                src_dir_fd=parent,
                dst_dir_fd=parent,
            )
        except OSError as exc:
            try:
                os.unlink(temporary, dir_fd=parent)
            except OSError:
                pass
            fail_git(f"Restore could not write '{path}': {exc}")
    finally:
        _close(opened)


def _prune_empty(root_fd: int, components: tuple[str, ...]) -> None:
    for split in range(len(components), 0, -1):
        leaf = components[split - 1]
        try:
            parent, opened = _open_dirs(
                root_fd,
                components[: split - 1],
                create=False,
            )
        except OSError:
            return
        try:
            os.rmdir(leaf, dir_fd=parent)
        except OSError:
            return
        finally:
            _close(opened)


def _close(opened: list[int]) -> None:
    for descriptor in reversed(opened):
        os.close(descriptor)


def _scope(scope: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted({_relative(os.fsencode(item)) for item in scope}))


def _filter_scope(
    entries: dict[str, PlanEntry],
    scope: tuple[str, ...] | None,
) -> dict[str, PlanEntry]:
    if scope is None:
        return entries
    return {
        path: entry
        for path, entry in entries.items()
        if any(path == item or path.startswith(f"{item}/") for item in scope)
    }


def _same(_path: str, target: PlanEntry, current: PlanEntry | None) -> bool:
    if current is None:
        return False
    return (
        current.kind == target.kind
        and current.mode == target.mode
        and current.digest == target.digest
    )


def _tree_digest(entries: dict[str, PlanEntry]) -> str:
    payload = [
        [path, entries[path].kind, entries[path].mode, entries[path].digest]
        for path in sorted(entries)
    ]
    return _sha(_canonical(payload))


def _plan_digest(
    preview: Preview,
    expected: Stamp,
    target_digest: str,
    remove: tuple[str, ...],
    write: tuple[tuple[str, PlanEntry], ...],
) -> str:
    payload = [
        "checkpoint.restore.plan.v1",
        preview.preview_id,
        preview.checkpoint_id,
        preview.checkpoint_ref,
        preview.checkpoint_oid,
        expected.head_oid,
        expected.index_digest,
        expected.worktree_digest,
        target_digest,
        list(remove),
        [[path, entry.kind, entry.mode, entry.digest] for path, entry in write],
    ]
    return _sha(_canonical(payload))


def _preview_for(plan: RestorePlan) -> Preview:
    # The plan keeps the checkpoint identity needed for the final ref check.
    return Preview(
        preview_id=plan.plan_digest,
        project_id="",
        session_id="",
        checkpoint_id="",
        checkpoint_ref=plan.checkpoint_ref,
        checkpoint_oid=plan.checkpoint_oid,
        expected=plan.expected,
        expires_at_ms=0,
    )


def _relative(raw: bytes | str) -> str:
    try:
        text = raw if isinstance(raw, str) else raw.decode("utf-8")
    except UnicodeError:
        fail_git("Restore path is not valid UTF-8")
    if text.startswith("/") or "\\" in text:
        fail_git("Restore path is not relative")
    parts = text.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        fail_git("Restore path escapes the worktree")
    if parts[0] == _GIT:
        fail_git("Restore path points into Git metadata")
    return "/".join(parts)


def _parts(path: str) -> tuple[str, ...]:
    return tuple(path.split("/"))


def _excluded(path: str) -> bool:
    return _parts(path) == _LOCK or path == _GIT or path.startswith(f"{_GIT}/")


def _canonical(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def _sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _stale(message: str) -> None:
    raise AconsoleError(
        code=ErrorCode.MERGE_PREVIEW_STALE,
        category=ErrorCategory.VALIDATION,
        message=message,
    )


RestoreWorkspace = CheckpointRestoreAdapter
WorktreeStamp = Stamp
