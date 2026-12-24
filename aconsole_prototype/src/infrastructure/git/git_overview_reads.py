"""Read the state of a project's repository: branch, refs, history and its graph.

Read-only: every command is plumbing or ``log`` under ``TrustedGitRunner``. An
empty repository, a detached HEAD, a merge in progress and a linked worktree
are reported as they are instead of failing.
"""

from __future__ import annotations

from pathlib import Path

from infrastructure.git.trusted_git_config import ref as safe_ref
from infrastructure.git.trusted_git_runner import TrustedGitRunner

_LOG_LIMIT = 200
_SEP = "\x1f"


def runner(root: Path) -> TrustedGitRunner:
    return TrustedGitRunner(root, timeout=10)


async def is_repository(git: TrustedGitRunner) -> bool:
    probe = await git.run("rev-parse", ("--is-inside-work-tree",), check=False)
    return probe.returncode == 0 and probe.text.strip() == "true"


async def git_overview(root: Path, target: str | None) -> dict[str, object]:
    """Branch, refs and the history of ``target`` (default: HEAD)."""
    git = runner(root)
    if not await is_repository(git):
        return {"repository": False}
    head = await git.run("rev-parse", ("--verify", "--quiet", "HEAD"), check=False)
    empty = head.returncode != 0
    dirs = (await git.run("rev-parse", ("--absolute-git-dir", "--git-common-dir"),
                          check=False)).text.split()
    branch = (await git.run("rev-parse", ("--abbrev-ref", "HEAD"), check=False)).text.strip()
    if empty and dirs:
        branch = _unborn(Path(dirs[0]))
    conflicts = await git.run("diff", ("--name-only", "--diff-filter=U", "-z"), check=False)
    merging = (await git.run("rev-parse", ("--verify", "--quiet", "MERGE_HEAD"),
                             check=False)).returncode == 0
    return {
        "repository": True, "empty": empty, "head": "" if empty else head.text.strip(),
        "branch": "" if branch == "HEAD" else branch, "detached": branch == "HEAD",
        "linked_worktree": len(dirs) == 2 and Path(root / dirs[0]).resolve()
        != Path(root / dirs[1]).resolve(),
        "merging": merging,
        "conflicts": [path for path in conflicts.text.split("\0") if path],
        "refs": await _refs(git),
        "history": [] if empty else await history(git, target),
    }


def _unborn(git_dir: Path) -> str:
    """The branch HEAD names before its first commit."""
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return head.removeprefix("ref: refs/heads/") if head.startswith("ref: ") else ""


async def _refs(git: TrustedGitRunner) -> list[dict[str, object]]:
    found = await git.run("for-each-ref", (
        "--format=" + _SEP.join(("%(refname)", "%(objectname)", "%(HEAD)", "%(upstream:short)",
                                 "%(upstream:track)", "%(committerdate:unix)")),
        "--sort=-committerdate", "refs/heads", "refs/remotes"), check=False)
    refs: list[dict[str, object]] = []
    for line in found.text.splitlines():
        name, oid, current, upstream, track, stamp = (line.split(_SEP) + [""] * 6)[:6]
        if name.endswith("/HEAD"):
            continue
        remote = name.startswith("refs/remotes/")
        refs.append({
            "name": name.removeprefix("refs/remotes/" if remote else "refs/heads/"),
            "ref": name, "oid": oid, "current": current == "*", "remote": remote,
            "upstream": upstream, "track": track.strip("[]"),
            "at_ms": int(stamp) * 1000 if stamp.isdecimal() else None})
    return refs


async def history(git: TrustedGitRunner, target: str | None) -> list[dict[str, object]]:
    """Commits of ``target`` with the graph line ``git log --graph`` draws for each."""
    start = "HEAD" if not target else safe_ref(target)
    found = await git.run("log", (
        "--graph", "--no-color", f"--max-count={_LOG_LIMIT}", "--date-order",
        f"--format={_SEP}%H{_SEP}%P{_SEP}%an{_SEP}%at{_SEP}%D{_SEP}%s", start, "--"), check=False)
    if found.returncode != 0:
        return []
    rows: list[dict[str, object]] = []
    for line in found.text.splitlines():
        graph, _, rest = line.partition(_SEP)
        if not rest:
            rows.append({"graph": graph})
            continue
        oid, parents, author, stamp, refs, subject = (rest.split(_SEP) + [""] * 6)[:6]
        rows.append({
            "graph": graph, "oid": oid, "parents": parents.split(), "author": author,
            "at_ms": int(stamp) * 1000 if stamp.isdecimal() else None,
            "refs": [item.strip() for item in refs.split(",") if item.strip()],
            "subject": subject})
    return rows
