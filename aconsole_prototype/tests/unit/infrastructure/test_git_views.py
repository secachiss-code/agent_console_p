"""Read-only Git screens: status, refs, history, comparisons and patches."""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

from infrastructure.git.git_change_reads import change_list, file_patch
from infrastructure.git.git_overview_reads import git_overview

_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null"}


def _git(root: Path, *args: str) -> str:
    return subprocess.run(("git", "-c", "init.defaultBranch=main", *args), cwd=root, env=_ENV,
                          check=True, capture_output=True, text=True).stdout.strip()


def test_empty_repository(tmp_path: Path) -> None:
    _ = _git(tmp_path, "init", "-q")
    found = asyncio.run(git_overview(tmp_path, None))
    assert found["empty"] is True and found["branch"] == "main" and found["history"] == []
    _ = (tmp_path / "a.txt").write_text("x\n")
    listed = asyncio.run(change_list(tmp_path, "worktree"))
    assert [(f["status"], f["path"]) for f in listed["files"]] == [("?", "a.txt")]  # pyright: ignore[reportIndexIssue, reportGeneralTypeIssues, reportUnknownVariableType, reportArgumentType]


def test_history_and_comparisons(tmp_path: Path) -> None:
    _ = _git(tmp_path, "init", "-q")
    _ = (tmp_path / "reader.py").write_text("a = 1\nb = 2\n")
    _ = (tmp_path / "logo.bin").write_bytes(b"\0\1\2")
    _ = _git(tmp_path, "add", ".")
    _ = _git(tmp_path, "commit", "-qm", "first")
    _ = _git(tmp_path, "checkout", "-qb", "feature")
    _ = _git(tmp_path, "mv", "reader.py", "parser.py")
    _ = (tmp_path / "logo.bin").write_bytes(b"\0\3")
    _ = _git(tmp_path, "commit", "-qam", "rename")
    oid = _git(tmp_path, "rev-parse", "HEAD")
    _ = (tmp_path / "parser.py").write_text("a = 1\nb = 3\n")
    _ = _git(tmp_path, "add", "parser.py")
    _ = (tmp_path / "parser.py").write_text("a = 0\nb = 3\n")

    overview = asyncio.run(git_overview(tmp_path, None))
    assert overview["branch"] == "feature" and overview["detached"] is False
    assert {ref["name"] for ref in overview["refs"]} == {"main", "feature"}  # pyright: ignore[reportGeneralTypeIssues, reportUnknownVariableType]
    subjects = [row.get("subject") for row in overview["history"] if "oid" in row]  # pyright: ignore[reportGeneralTypeIssues, reportUnknownVariableType, reportUnknownMemberType]
    assert subjects == ["rename", "first"]

    commit = asyncio.run(change_list(tmp_path, "commit", oid))
    files = {f["path"]: f for f in commit["files"]}  # pyright: ignore[reportGeneralTypeIssues, reportUnknownVariableType]
    assert files["parser.py"]["status"] == "R" and files["parser.py"]["old_path"] == "reader.py"
    assert files["logo.bin"]["binary"] is True
    staged = asyncio.run(change_list(tmp_path, "staged"))
    assert [(f["path"], f["added"], f["removed"]) for f in staged["files"]] == [  # pyright: ignore[reportGeneralTypeIssues, reportUnknownVariableType]
        ("parser.py", 1, 1)]
    patch = asyncio.run(file_patch(tmp_path, "worktree", "parser.py"))
    assert "-a = 1\n+a = 0\n" in str(patch["diff"])
    between = asyncio.run(change_list(tmp_path, "between", "feature", "main"))
    assert {f["path"] for f in between["files"]} == {"parser.py", "logo.bin"}  # pyright: ignore[reportGeneralTypeIssues, reportUnknownVariableType]

    _ = _git(tmp_path, "checkout", "-q", "--detach", oid)
    assert asyncio.run(git_overview(tmp_path, None))["detached"] is True


def test_not_a_repository(tmp_path: Path) -> None:
    assert asyncio.run(git_overview(tmp_path, None)) == {"repository": False}
