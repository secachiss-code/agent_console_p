"""Read patches and search tracked text inside the selected project directory."""

from pathlib import Path

from infrastructure.git.trusted_git_runner import TrustedGitRunner

_CHECKPOINTS = "refs/aconsole/checkpoints/"
_WORKTREE = "worktree"
_DIFF_FLAGS = ("--no-color", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all")
_PATCH_LIMIT = 256_000


async def workspace_diff(root: Path, selection: str | None) -> dict[str, object]:
    git = TrustedGitRunner(root, timeout=8)
    probe = await git.run("rev-parse", ("--is-inside-work-tree",), check=False)
    if probe.returncode != 0 or probe.text.strip() != "true":
        return {"choices": (), "data": None, "empty": "This folder is not a Git repository."}
    refs = await git.execute("for-each-ref", (
        "--count=99", "--sort=-creatordate", "--format=%(refname)", _CHECKPOINTS,
    ))
    checkpoints = tuple(ref for ref in refs.splitlines() if ref.startswith(_CHECKPOINTS))
    choices = ({"id": _WORKTREE, "title": "Working tree"}, *(
        {"id": ref, "title": ref.removeprefix(_CHECKPOINTS)} for ref in checkpoints
    ))
    selected = selection or _WORKTREE
    if selected not in {_WORKTREE, *checkpoints}:
        return {"choices": choices, "data": None, "empty": "Checkpoint is unavailable."}
    head = await git.run("rev-parse", ("--verify", "HEAD"), check=False)
    if head.returncode != 0:
        return {"choices": choices, "data": None, "empty": "The repository has no commits yet."}
    targets = ("HEAD",) if selected == _WORKTREE else (f"{selected}^", selected)
    patch = await git.run("diff", (*_DIFF_FLAGS, *targets, "--", "."))
    text = patch.text
    return {"choices": choices, "selected": selected, "data": {
        "checkpoint_id": selected, "ref": "HEAD" if selected == _WORKTREE else selected,
        "diff": text[:_PATCH_LIMIT], "truncated": len(text) > _PATCH_LIMIT,
    }}


async def search_tracked(root: Path, project_id: str, query: str) -> tuple[dict[str, object], ...]:
    git = TrustedGitRunner(root, timeout=8)
    probe = await git.run("rev-parse", ("--is-inside-work-tree",), check=False)
    if probe.returncode != 0 or probe.text.strip() != "true":
        return ()
    # Using --fixed-strings keeps the project search a literal match.
    found = await git.run("grep", (
        "--no-textconv", "--no-color", "-z", "-n", "-I", "-m", "4",
        "--fixed-strings", "-f", "-", "--", ".",
    ), stdin_payload=(query + "\n").encode(), check=False)
    if found.returncode not in (0, 1):
        raise ValueError("Could not search tracked project files.")
    hits: list[dict[str, object]] = []
    for entry in found.text.split("\n"):
        path, separator, rest = entry.partition("\x00")
        line, _, snippet = rest.partition("\x00")
        if separator and line.isdecimal():
            hits.append({"project_id": project_id, "path": path,
                         "line": int(line), "content_snippet": snippet[:500]})
            if len(hits) == 100:
                break
    return tuple(hits)
