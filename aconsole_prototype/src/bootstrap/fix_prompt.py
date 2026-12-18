"""The task a model gets for one finding: the finding, its place, and what the index knows."""

from __future__ import annotations

from pathlib import Path

from contracts.finding_fix_dto import FixTarget
from contracts.project_state_dto import LinkItem, SymbolItem

_AROUND = 15
_LINKS = 30


def fix_prompt(
    target: FixTarget, copy: Path, line: int, links: tuple[LinkItem, ...],
    symbols: tuple[SymbolItem, ...],
) -> str:
    excerpt = _excerpt(copy / target.path, line)
    holder = next((item for item in reversed(symbols)
                   if item.line_start <= line <= item.line_end), None)
    uses = sorted({item.path for item in links if item.direction == "out"})[:_LINKS]
    users = sorted({item.path for item in links if item.direction == "in"})[:_LINKS]
    parts = [
        "You are fixing exactly one finding of a static analyzer in a copy of a project.",
        "The current folder is the project root. Edit files in place.",
        "",
        f"Analyzer: {target.extension_id}/{target.check_id}",
        f"Rule: {target.rule} ({target.severity})",
        f"Place: {target.path}:{line}",
        f"Message: {target.message}",
    ]
    if holder is not None:
        place = f"lines {holder.line_start}-{holder.line_end}"
        parts.append(f"Inside: {holder.kind} {holder.name} ({place})")
    parts += ["", "Source around the place:", "```", excerpt, "```"]
    if uses:
        parts += ["", "Files this file imports (from the project index):", *uses]
    if users:
        parts += ["", "Files that import this file:", *users]
    parts += [
        "",
        "Rules:",
        "- Make the smallest change that removes the cause of this finding.",
        "- Keep behaviour and public names; change other files only when the fix needs it.",
        "- Do not silence the analyzer (no noqa, type: ignore, pyright: ignore, disabled rules)",
        "  unless there is no real fix; then say why.",
        "- Do not run commands, install packages, or touch unrelated code.",
        "- Finish with one short sentence describing the change.",
    ]
    return "\n".join(parts)


def _excerpt(path: Path, line: int) -> str:
    try:
        lines = path.read_text("utf-8", "replace").splitlines()
    except OSError:
        return "(the file could not be read)"
    start, end = max(1, line - _AROUND), min(len(lines), line + _AROUND)
    return "\n".join(f"{number:>5}{'>' if number == line else ' '} {lines[number - 1]}"
                     for number in range(start, end + 1))
