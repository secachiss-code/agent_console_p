"""Shadow checkpoint of one worktree through a private Git index.

The commit is stored only under ``refs/aconsole/checkpoints/``. ``HEAD``,
ordinary refs, and the user index bytes stay unchanged. The temporary
index is removed on success and on failure.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from infrastructure.git.worktree_git import WorktreeGit, fail_git, require_oid

_PREFIX = "refs/aconsole/checkpoints/"
_LOCK = ".aconsole/lock"


@dataclass(frozen=True, slots=True)
class _View:
    head: str
    git_dir: str
    common_dir: str
    linked: bool
    index_hash: str
    refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _LinkedWorktreeReport:
    """Identity of the worktree and the before/after preservation check."""

    worktree: str
    linked: bool
    git_dir: str
    common_dir: str
    head_before: str
    head_after: str
    head_preserved: bool
    ordinary_refs_before: tuple[str, ...]
    ordinary_refs_after: tuple[str, ...]
    refs_preserved: bool
    index_hash_before: str
    index_hash_after: str
    index_preserved: bool


@dataclass(frozen=True, slots=True)
class _ShadowCheckpoint:
    oid: str
    ref: str
    tree_oid: str
    index_hash_before: str
    index_hash_after: str
    worktree_report: _LinkedWorktreeReport


class CheckpointEngine:
    """Capture staged and unstaged bytes without moving the user index."""

    def create_shadow_checkpoint(
        self, worktree: Path, *, ref: str | None = None
    ) -> _ShadowCheckpoint:
        """Return the snapshot ``oid`` and checkpoint ``ref``.

        ``index_hash_before`` and ``index_hash_after`` are SHA-256 of the
        user index (the empty digest when that file is absent).
        ``worktree_report`` says whether the worktree is linked and whether
        ``HEAD``, ordinary refs, and the index stayed unchanged.
        """
        root = Path(worktree).resolve()
        if not root.is_dir():
            fail_git("Checkpoint worktree is not a directory")
        checkpoint_ref = _checkpoint_ref(ref)
        runner = WorktreeGit(root)
        before = _observe(runner)
        base_tree = _base_tree(runner, before.head)
        published = False
        accepted = False
        private_dir = Path(tempfile.mkdtemp(prefix="aconsole-index-"))
        private_index = private_dir / "index"
        try:
            try:
                _ = runner.run("read-tree", base_tree, index=private_index)
                _ = runner.run("add", "-A", "--", ".", index=private_index)
                _ = runner.run(
                    "update-index", "--force-remove", "--", _LOCK, index=private_index
                )
                tree_oid = runner.write_tree(index_file=private_index)
                oid = _commit(runner, tree_oid, before.head)
                _ = runner.run("update-ref", checkpoint_ref, oid)
                published = True
            finally:
                shutil.rmtree(private_dir, ignore_errors=True)
            after = _observe(runner)
            report = _report(root, before, after)
            preserved = report.head_preserved and report.refs_preserved and report.index_preserved
            if not preserved:
                fail_git("Shadow checkpoint changed HEAD, ordinary refs, or the user index")
            snapshot = _ShadowCheckpoint(
                oid=oid,
                ref=checkpoint_ref,
                tree_oid=tree_oid,
                index_hash_before=before.index_hash,
                index_hash_after=after.index_hash,
                worktree_report=report,
            )
            accepted = True
            return snapshot
        finally:
            if published and not accepted:
                _ = runner.run("update-ref", "-d", checkpoint_ref, check=False)


def _commit(runner: WorktreeGit, tree_oid: str, head: str) -> str:
    if head:
        return runner.run("commit-tree", tree_oid, "-p", head, "-m", "checkpoint").oid
    return runner.run("commit-tree", tree_oid, "-m", "checkpoint").oid


def _base_tree(runner: WorktreeGit, head: str) -> str:
    if head:
        return runner.run("rev-parse", f"{head}^{{tree}}").oid
    return runner.run("hash-object", "-t", "tree", "-w", "--stdin", stdin=b"").oid


def _observe(runner: WorktreeGit) -> _View:
    probe = runner.run("rev-parse", "--verify", "--quiet", "HEAD", check=False)
    head = "" if probe.returncode != 0 else require_oid(probe.stdout)
    git_dir = _abs(runner.run("rev-parse", "--absolute-git-dir").stdout)
    common = _abs(runner.run("rev-parse", "--path-format=absolute", "--git-common-dir").stdout)
    index = _abs(runner.run("rev-parse", "--path-format=absolute", "--git-path", "index").stdout)
    listed = runner.run("for-each-ref", "--format=%(refname) %(objectname)").stdout
    refs = tuple(sorted(
        line for line in listed.splitlines() if line and not line.startswith("refs/aconsole/")
    ))
    payload = index.read_bytes() if index.is_file() else b""
    digest = hashlib.sha256(payload).hexdigest()
    return _View(head, str(git_dir), str(common), git_dir != common, digest, refs)


def _report(worktree: Path, before: _View, after: _View) -> _LinkedWorktreeReport:
    return _LinkedWorktreeReport(
        worktree=str(worktree),
        linked=before.linked,
        git_dir=before.git_dir,
        common_dir=before.common_dir,
        head_before=before.head,
        head_after=after.head,
        head_preserved=before.head == after.head,
        ordinary_refs_before=before.refs,
        ordinary_refs_after=after.refs,
        refs_preserved=before.refs == after.refs,
        index_hash_before=before.index_hash,
        index_hash_after=after.index_hash,
        index_preserved=before.index_hash == after.index_hash,
    )


def _checkpoint_ref(ref: str | None) -> str:
    if ref is None:
        return f"{_PREFIX}{uuid.uuid7().hex}"
    body = ref.removeprefix(_PREFIX)
    parts = body.split("/")
    bad_part = any(part in {"", ".", ".."} or part.startswith("-") for part in parts)
    bad_char = any(char in body for char in " \t\n~^:?*[\\")
    if body == ref or not parts or bad_part or bad_char:
        fail_git("Checkpoint ref must stay under refs/aconsole/checkpoints/")
    return ref


def _abs(text: str) -> Path:
    return Path(text.strip()).resolve()
