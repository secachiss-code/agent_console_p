"""List changed files of one comparison and read the patch of one of them.

Comparisons: ``worktree`` (working files against the Git index, with untracked
files), ``staged`` (index against HEAD), ``head`` (working files against HEAD),
``commit`` (a commit against one of its parents) and ``between`` (a branch or
commit against ``base`` from their common ancestor). Everything is read-only.
"""

from __future__ import annotations

from pathlib import Path

from infrastructure.git.git_overview_reads import is_repository, runner
from infrastructure.git.trusted_git_config import ref as safe_ref
from infrastructure.git.trusted_git_runner import TrustedGitRunner

MODES = ("worktree", "staged", "head", "commit", "between")
_FLAGS = ("--no-color", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all", "-M")
_PATCH_LIMIT = 256_000
_UNTRACKED_LIMIT = 500


async def change_list(
    root: Path, mode: str, target: str | None = None, base: str | None = None, parent: int = 1,
) -> dict[str, object]:
    git = runner(root)
    if not await is_repository(git):
        return {"repository": False, "files": []}
    targets = await _targets(git, mode, target, base, parent)
    if targets is None:
        return {"repository": True, "files": [], "empty": "Нет версии для сравнения."}
    statuses = await git.run("diff", (*_FLAGS, "--name-status", "-z", *targets, "--"),
                             check=False)
    counts = await git.run("diff", (*_FLAGS, "--numstat", "-z", *targets, "--"), check=False)
    files = _merge(_statuses(statuses.text), _numstat(counts.text))
    if mode in ("worktree", "head"):
        files.extend(await _untracked(git, {str(item["path"]) for item in files}))
    return {"repository": True, "files": files, "targets": list(targets)}


async def file_patch(
    root: Path, mode: str, path: str, target: str | None = None, base: str | None = None,
    parent: int = 1,
) -> dict[str, object]:
    git = runner(root)
    targets = await _targets(git, mode, target, base, parent)
    if targets is None:
        return {"path": path, "diff": "", "note": "Нет версии для сравнения."}
    found = await git.run("diff", (*_FLAGS, *targets, "--", path), check=False)
    text = found.text
    if not text and mode in ("worktree", "head"):
        text = _added(root, path)
    note = "Двоичный файл" if "Binary files" in text[:2000] else ""
    return {"path": path, "diff": text[:_PATCH_LIMIT], "truncated": len(text) > _PATCH_LIMIT,
            "note": note}


async def _targets(
    git: TrustedGitRunner, mode: str, target: str | None, base: str | None, parent: int,
) -> tuple[str, ...] | None:
    if mode == "worktree":
        return ()
    if mode == "staged":
        return ("--cached",) if await _has_head(git) else ("--cached", await _empty_tree(git))
    if mode == "head":
        return ("HEAD",) if await _has_head(git) else None
    if mode == "commit" and target:
        oid = safe_ref(target)
        parents = (await git.run("rev-parse", (f"{oid}^@",), check=False)).text.split()
        start = parents[parent - 1] if 0 < parent <= len(parents) else await _empty_tree(git)
        return (start, oid)
    if mode == "between" and target and base:
        common = await git.run("merge-base", (safe_ref(base), safe_ref(target)), check=False)
        return (common.text.strip(), safe_ref(target)) if common.returncode == 0 else None
    return None


async def _has_head(git: TrustedGitRunner) -> bool:
    return (await git.run("rev-parse", ("--verify", "--quiet", "HEAD"), check=False)
            ).returncode == 0


async def _empty_tree(git: TrustedGitRunner) -> str:
    return (await git.run("hash-object", ("-t", "tree", "--stdin"), stdin_payload=b"")).oid


def _statuses(text: str) -> list[dict[str, object]]:
    parts = text.split("\0")
    found: list[dict[str, object]] = []
    index = 0
    while index < len(parts) - 1:
        status = parts[index]
        if status[:1] in ("R", "C"):
            found.append({"status": status[0], "old_path": parts[index + 1],
                          "path": parts[index + 2]})
            index += 3
        elif status:
            found.append({"status": status[0], "path": parts[index + 1]})
            index += 2
        else:
            index += 1
    return found


def _numstat(text: str) -> dict[str, tuple[int | None, int | None]]:
    """``-`` counts mark a binary file."""
    parts = text.split("\0")
    found: dict[str, tuple[int | None, int | None]] = {}
    index = 0
    while index < len(parts):
        fields = parts[index].split("\t")
        if len(fields) < 3:
            index += 1
            continue
        path = fields[2]
        if not path:  # a rename: the old and new paths follow
            path = parts[index + 2] if index + 2 < len(parts) else ""
            index += 2
        added, removed = (int(value) if value.isdecimal() else None for value in fields[:2])
        found[path] = (added, removed)
        index += 1
    return found


def _merge(statuses: list[dict[str, object]],
           counts: dict[str, tuple[int | None, int | None]]) -> list[dict[str, object]]:
    for item in statuses:
        added, removed = counts.get(str(item["path"]), (0, 0))
        item.update(added=added, removed=removed, binary=added is None)
    return statuses


async def _untracked(git: TrustedGitRunner, known: set[str]) -> list[dict[str, object]]:
    found = await git.run("ls-files", ("--others", "--exclude-standard", "-z"), check=False)
    paths = [path for path in found.text.split("\0") if path and path not in known]
    root = git.workspace
    files: list[dict[str, object]] = []
    for path in paths[:_UNTRACKED_LIMIT]:
        text = _read(root / path)
        files.append({"status": "?", "path": path, "added": None if text is None
                      else text.count("\n") + (not text.endswith("\n") and bool(text)),
                      "removed": 0, "binary": text is None})
    return files


def _read(path: Path) -> str | None:
    try:
        data = path.read_bytes()[:_PATCH_LIMIT * 4]
    except OSError:
        return None
    return None if b"\0" in data[:8000] else data.decode("utf-8", "replace")


def _added(root: Path, path: str) -> str:
    """The patch of an untracked file: all its lines are new."""
    target = (root / path).resolve()
    if root.resolve() not in target.parents:
        return ""
    text = _read(target)
    if text is None:
        size = target.stat().st_size if target.exists() else 0
        return f"Binary files /dev/null and b/{path} differ ({size} bytes)\n"
    lines = text.splitlines()
    body = "".join(f"+{line}\n" for line in lines)
    return (f"diff --git a/{path} b/{path}\nnew file\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n{body}")
