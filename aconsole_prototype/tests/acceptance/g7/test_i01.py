"""I01: choose the files a parser must read and the paths to drop."""

from __future__ import annotations

import hashlib
import os
import socket
from pathlib import Path

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.index.file_scanner import FileStamp, ScanDelta, scan


def _write(root: Path, relative: str, text: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")
    return path


def _stamp(root: Path, relative: str) -> FileStamp:
    data = (root / relative).read_bytes()
    return FileStamp(
        path=relative,
        digest=hashlib.sha256(data).hexdigest(),
        size=len(data),
    )


def _paths(stamps: tuple[FileStamp, ...]) -> tuple[str, ...]:
    return tuple(stamp.path for stamp in stamps)


def test_modified_and_removed_files_are_selected(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    _ = _write(root, "keep.py", "keep = True\n")
    _ = _write(root, "edit.py", "value = 1\n")
    _ = _write(root, "drop.py", "drop = True\n")
    previous = {name: _stamp(root, name) for name in ("keep.py", "edit.py", "drop.py")}
    before = dict(previous)

    _ = _write(root, "edit.py", "value = 2\n")
    (root / "drop.py").unlink()

    delta: ScanDelta = scan(root, previous)

    assert _paths(delta.updated) == ("edit.py",)
    assert delta.removed == ("drop.py",)
    assert "keep.py" not in _paths(delta.updated)
    assert previous == before
    edited = delta.updated[0]
    assert edited.digest == hashlib.sha256((root / "edit.py").read_bytes()).hexdigest()
    assert edited.size == (root / "edit.py").stat().st_size


def test_byte_change_with_same_size_and_mtime_is_updated(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    path = _write(root, "stable.py", "value = 1\n")
    before = path.stat()
    previous = {"stable.py": _stamp(root, "stable.py")}

    _ = path.write_text("value = 2\n", encoding="utf-8")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

    after = path.stat()
    assert after.st_size == before.st_size
    assert after.st_mtime_ns == before.st_mtime_ns

    delta = scan(root, previous)

    assert _paths(delta.updated) == ("stable.py",)
    assert delta.removed == ()
    assert delta.updated[0].digest != previous["stable.py"].digest


def test_new_files_and_removals_are_sorted(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    _ = _write(root, "z.py", "z = True\n")
    _ = _write(root, "a.py", "a = True\n")
    _ = _write(root, "m.ts", "export const m = true;\n")
    _ = _write(root, "ignored.txt", "not source\n")
    previous = {
        "z.py": _stamp(root, "z.py"),
        "gone-z.py": FileStamp(path="gone-z.py", digest="0" * 64, size=0),
        "gone-a.py": FileStamp(path="gone-a.py", digest="0" * 64, size=0),
    }

    delta = scan(root, previous)

    assert _paths(delta.updated) == ("a.py", "m.ts")
    assert delta.removed == ("gone-a.py", "gone-z.py")


def test_all_parser_suffixes_are_selected(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    for name in ("a.py", "b.cs", "c.rs", "d.ts", "e.tsx", "f.txt"):
        _ = _write(root, name, "source\n")

    delta = scan(root, {})

    assert _paths(delta.updated) == ("a.py", "b.cs", "c.rs", "d.ts", "e.tsx")
    assert delta.removed == ()


def test_excluded_directories_and_symlinks_never_reach_the_parser(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    _ = _write(root, "src/app.py", "app = True\n")
    _ = _write(root, "src/note.txt", "not source\n")
    _ = _write(root, ".git/secret.py", "git = True\n")
    _ = _write(root, ".venv/lib.py", "venv = True\n")
    _ = _write(root, "node_modules/pkg/index.ts", "export const pkg = true;\n")
    _ = _write(outside, "secret.py", "secret = True\n")
    _ = _write(outside, "pkg/inner.ts", "export const inner = true;\n")

    (root / "escape.py").symlink_to(outside / "secret.py")
    (root / "escape_dir").symlink_to(outside / "pkg", target_is_directory=True)
    (root / "broken.py").symlink_to(root / "missing.py")

    delta = scan(root, {})

    assert _paths(delta.updated) == ("src/app.py",)
    assert delta.removed == ()


def test_io_failure_keeps_the_previous_inventory(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    _ = _write(root, "keep.py", "keep = True\n")
    _ = _write(root, "drop.py", "drop = True\n")
    previous = {
        "keep.py": _stamp(root, "keep.py"),
        "drop.py": _stamp(root, "drop.py"),
        "broken.py": FileStamp(path="broken.py", digest="0" * 64, size=0),
    }
    before = dict(previous)
    (root / "drop.py").unlink()

    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        # Through the descriptor: the full path may be longer than a socket address allows.
        folder = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            listener.bind(f"/proc/self/fd/{folder}/broken.py")
        finally:
            os.close(folder)
        with pytest.raises(AconsoleError) as caught:
            _ = scan(root, previous)
    finally:
        listener.close()

    assert caught.value.code == ErrorCode.CODEGRAPH_PARSE_ERROR
    assert caught.value.category == ErrorCategory.INFRA
    assert caught.value.details["path"] == "broken.py"
    assert previous == before
    assert "drop.py" in previous


def test_missing_root_is_rejected(tmp_path: Path) -> None:
    previous = {"keep.py": FileStamp(path="keep.py", digest="0" * 64, size=0)}
    before = dict(previous)

    with pytest.raises(AconsoleError) as caught:
        _ = scan(tmp_path / "missing", previous)

    assert caught.value.code == ErrorCode.INVALID_PARAMS
    assert caught.value.category == ErrorCategory.VALIDATION
    assert previous == before
