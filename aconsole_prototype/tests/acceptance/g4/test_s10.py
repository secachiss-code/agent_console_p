"""S10: plan and apply a checkpoint tree without moving HEAD or the index."""

from __future__ import annotations

import asyncio
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, override

import pytest

from application.use_cases.restore_checkpoint import Preview
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from infrastructure.git.checkpoint_engine import CheckpointEngine
from infrastructure.git.checkpoint_restore_adapter import (
    CheckpointRestoreAdapter,
    PlanEntry,
    RestorePlan,
)

type _Kind = Literal["file", "symlink"]

_NOW = 1_700_000_000_000
_REF = "refs/aconsole/checkpoints/A"
_LIMIT = 30.0


@dataclass(frozen=True, slots=True)
class _Spec:
    kind: _Kind
    payload: bytes


@dataclass(frozen=True, slots=True)
class _Snap:
    kind: _Kind
    payload: bytes


class _Checkpoint(Protocol):
    @property
    def ref(self) -> str: ...
    @property
    def oid(self) -> str: ...


def _file(payload: bytes) -> _Spec:
    return _Spec("file", payload)


def _link(target: str) -> _Spec:
    return _Spec("symlink", os.fsencode(target))


def test_restore_returns_files_and_symlinks_and_keeps_head_index(tmp_path: Path) -> None:
    asyncio.run(_restore_files_and_links(tmp_path))


async def _restore_files_and_links(tmp_path: Path) -> None:
    root, home = _repo(
        tmp_path,
        {
            "keep.txt": _file(b"keep-A"),
            "link": _link("keep.txt"),
            "dir/nested.txt": _file(b"nested-A"),
        },
    )
    checkpoint = _checkpoint(root)
    adapter = CheckpointRestoreAdapter(root)
    head, ref, index = _git_state(root)
    _ = (root / "keep.txt").write_bytes(b"keep-B")
    (root / "link").unlink()
    _ = (root / "link").write_bytes(b"leaf-B")
    _ = (root / "dir" / "nested.txt").write_bytes(b"nested-B")
    _ = (root / "added.txt").write_bytes(b"added-B")
    preview = _preview(adapter, checkpoint.ref, checkpoint.oid)

    plan, backup_ref = await _apply(adapter, preview)
    assert plan.target_digest
    assert _git(root, home, "rev-parse", backup_ref)
    assert (root / "keep.txt").read_bytes() == b"keep-A"
    assert (root / "link").is_symlink()
    assert os.readlink(root / "link") == "keep.txt"
    assert (root / "dir" / "nested.txt").read_bytes() == b"nested-A"
    assert not (root / "added.txt").exists()
    assert _git_state(root) == (head, ref, index)


def test_parent_symlink_is_rejected_before_the_first_write(tmp_path: Path) -> None:
    asyncio.run(_parent_symlink(tmp_path))


async def _parent_symlink(tmp_path: Path) -> None:
    root, _ = _repo(tmp_path, {"linkdir/file.txt": _file(b"A")})
    checkpoint = _checkpoint(root)
    adapter = CheckpointRestoreAdapter(root)
    sentinel = tmp_path / "sentinel"
    sentinel.mkdir()
    marker = sentinel / "marker.txt"
    _ = marker.write_bytes(b"outside")
    (root / "linkdir" / "file.txt").unlink()
    (root / "linkdir").rmdir()
    (root / "linkdir").symlink_to(sentinel, target_is_directory=True)
    before = _snap(root)
    preview = _preview(adapter, checkpoint.ref, checkpoint.oid)

    plan = await asyncio.wait_for(adapter.prepare(preview), _LIMIT)
    backup_ref = await asyncio.wait_for(adapter.backup(plan.expected), _LIMIT)
    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(adapter.apply_verified(plan), _LIMIT)
    assert caught.value.code == ErrorCode.GIT_COMMAND_FAILED
    assert _snap(root) == before
    assert marker.read_bytes() == b"outside"
    assert _git(root, tmp_path / "home", "rev-parse", backup_ref)


def test_leaf_symlink_is_replaced_without_following_the_sentinel(tmp_path: Path) -> None:
    asyncio.run(_leaf_symlink(tmp_path))


async def _leaf_symlink(tmp_path: Path) -> None:
    root, _ = _repo(tmp_path, {"node": _file(b"node-A")})
    checkpoint = _checkpoint(root)
    adapter = CheckpointRestoreAdapter(root)
    sentinel = tmp_path / "sentinel.txt"
    _ = sentinel.write_bytes(b"outside")
    (root / "node").unlink()
    (root / "node").symlink_to(sentinel)
    preview = _preview(adapter, checkpoint.ref, checkpoint.oid)

    _, backup_ref = await _apply(adapter, preview)
    assert sentinel.read_bytes() == b"outside"
    assert not (root / "node").is_symlink()
    assert (root / "node").read_bytes() == b"node-A"
    assert _git(root, tmp_path / "home", "rev-parse", backup_ref)


def test_scope_leaves_paths_outside_the_plan_untouched(tmp_path: Path) -> None:
    asyncio.run(_scoped_restore(tmp_path))


async def _scoped_restore(tmp_path: Path) -> None:
    root, _ = _repo(
        tmp_path,
        {
            "src/a.txt": _file(b"src-A"),
            "other.txt": _file(b"other-A"),
        },
    )
    checkpoint = _checkpoint(root)
    adapter = CheckpointRestoreAdapter(root, scope=("src",))
    head, ref, index = _git_state(root)
    _ = (root / "src" / "a.txt").write_bytes(b"src-B")
    _ = (root / "src" / "extra.txt").write_bytes(b"extra-B")
    _ = (root / "other.txt").write_bytes(b"other-B")
    _ = (root / "outside.txt").write_bytes(b"outside-B")
    preview = _preview(adapter, checkpoint.ref, checkpoint.oid)

    _, backup_ref = await _apply(adapter, preview)
    assert (root / "src" / "a.txt").read_bytes() == b"src-A"
    assert not (root / "src" / "extra.txt").exists()
    assert (root / "other.txt").read_bytes() == b"other-B"
    assert (root / "outside.txt").read_bytes() == b"outside-B"
    assert _git_state(root) == (head, ref, index)
    assert _git(root, tmp_path / "home", "rev-parse", backup_ref)


def test_unexpected_nonempty_directory_stops_a_file_write(tmp_path: Path) -> None:
    asyncio.run(_nonempty_directory(tmp_path))


class _HiddenAdapter(CheckpointRestoreAdapter):
    """Fixture seam: hide one path from the B map as if it were out of scope."""

    def __init__(self, root: Path, hidden: str) -> None:
        super().__init__(root)
        self._hidden: str = hidden

    @override
    def _scan_current(self) -> dict[str, PlanEntry]:
        entries = super()._scan_current()
        _ = entries.pop(self._hidden, None)
        return entries


async def _nonempty_directory(tmp_path: Path) -> None:
    root, home = _repo(tmp_path, {"swap": _file(b"A")})
    checkpoint = _checkpoint(root)
    adapter = _HiddenAdapter(root, "swap/foreign.txt")
    (root / "swap").unlink()
    (root / "swap").mkdir()
    _ = (root / "swap" / "foreign.txt").write_bytes(b"foreign")
    preview = _preview(adapter, checkpoint.ref, checkpoint.oid)

    plan = await asyncio.wait_for(adapter.prepare(preview), _LIMIT)
    backup_ref = await asyncio.wait_for(adapter.backup(plan.expected), _LIMIT)
    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(adapter.apply_verified(plan), _LIMIT)
    assert caught.value.code == ErrorCode.GIT_COMMAND_FAILED
    assert "non-empty directory" in caught.value.message
    assert (root / "swap" / "foreign.txt").read_bytes() == b"foreign"
    assert _git(root, home, "rev-parse", backup_ref)


def test_stale_stamp_does_not_write_and_the_backup_still_resolves(
    tmp_path: Path,
) -> None:
    asyncio.run(_stale_stamp(tmp_path))


async def _stale_stamp(tmp_path: Path) -> None:
    root, home = _repo(tmp_path, {"keep.txt": _file(b"keep-A")})
    checkpoint = _checkpoint(root)
    adapter = CheckpointRestoreAdapter(root)
    head, ref, index = _git_state(root)
    _ = (root / "keep.txt").write_bytes(b"keep-B")
    preview = _preview(adapter, checkpoint.ref, checkpoint.oid)
    plan = await asyncio.wait_for(adapter.prepare(preview), _LIMIT)
    backup_ref = await asyncio.wait_for(adapter.backup(plan.expected), _LIMIT)
    _ = (root / "keep.txt").write_bytes(b"keep-C")
    before = _snap(root)

    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(adapter.apply_verified(plan), _LIMIT)
    assert caught.value.code == ErrorCode.MERGE_PREVIEW_STALE
    assert _snap(root) == before
    assert _git_state(root) == (head, ref, index)
    assert _git(root, home, "show", f"{backup_ref}:keep.txt") == "keep-B"


def _repo(tmp_path: Path, files: dict[str, _Spec]) -> tuple[Path, Path]:
    home = tmp_path / "home"
    root = (tmp_path / "repo").resolve()
    home.mkdir()
    root.mkdir()
    _ = _git(root, home, "init", "-b", "main")
    _ = _git(root, home, "config", "core.autocrlf", "false")
    for relative, spec in files.items():
        path = root.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        if spec.kind == "symlink":
            _ = path.symlink_to(os.fsdecode(spec.payload))
        else:
            _ = path.write_bytes(spec.payload)
    _ = _git(root, home, "add", "-A")
    _ = _git(root, home, "commit", "-m", "A")
    return root, home


def _checkpoint(root: Path) -> _Checkpoint:
    return CheckpointEngine().create_shadow_checkpoint(root, ref=_REF)


def _preview(adapter: CheckpointRestoreAdapter, ref: str, oid: str) -> Preview:
    return Preview(
        preview_id="preview-1",
        project_id="prj-1",
        session_id="ses-1",
        checkpoint_id="checkpoint-A",
        checkpoint_ref=ref,
        checkpoint_oid=oid,
        expected=adapter.stamp(),
        expires_at_ms=_NOW + 60_000,
    )


async def _apply(
    adapter: CheckpointRestoreAdapter,
    preview: Preview,
) -> tuple[RestorePlan, str]:
    plan = await asyncio.wait_for(adapter.prepare(preview), _LIMIT)
    backup_ref = await asyncio.wait_for(adapter.backup(plan.expected), _LIMIT)
    await asyncio.wait_for(adapter.apply_verified(plan), _LIMIT)
    return plan, backup_ref


def _git_state(root: Path) -> tuple[bytes, bytes, bytes]:
    return (
        (root / ".git" / "HEAD").read_bytes(),
        (root / ".git" / "refs" / "heads" / "main").read_bytes(),
        (root / ".git" / "index").read_bytes(),
    )


def _snap(root: Path) -> dict[str, _Snap]:
    found: dict[str, _Snap] = {}
    for directory, _, files in os.walk(root, followlinks=False):
        current = Path(directory)
        for name in files:
            path = current / name
            relative = path.relative_to(root).as_posix()
            if relative == ".git" or relative.startswith(".git/"):
                continue
            if path.is_symlink():
                found[relative] = _Snap(
                    "symlink",
                    os.fsencode(os.readlink(path)),
                )
            else:
                found[relative] = _Snap("file", path.read_bytes())
    return found


def _git(repo: Path, home: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=_env(home),
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _env(home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "AConsole",
        "GIT_AUTHOR_EMAIL": "aconsole@localhost",
        "GIT_COMMITTER_NAME": "AConsole",
        "GIT_COMMITTER_EMAIL": "aconsole@localhost",
    }
