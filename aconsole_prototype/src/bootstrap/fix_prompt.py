"""The task a model gets for one finding: a stable start, then the finding itself.

The start (rules, project outline, the file's outline) is the same for every
fix of a batch in the same file and comes first, so a provider can reuse its
prompt cache between the clean sessions of a batch. Everything that changes
from one finding to the next (place, message, the lines around it) comes last.
The hashes name the exact UTF-8 text passed to the CLI; the CLI adds its own
system prompt, which AConsole cannot see.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from contracts.finding_fix_dto import FixPrompt, FixTarget
from contracts.project_state_dto import LinkItem, SymbolItem

RULES_VERSION = "aconsole-fix-rules/2"
_AROUND = 15
_LINKS = 30
_SYMBOLS = 60
_FOLDERS = 40

_SYSTEM = f"""# AConsole fix ({RULES_VERSION})
You fix exactly one finding of a static analyzer in a private copy of a project.
The current folder is the project root of the copy. Edit files in place.

Rules:
- Make the smallest change that removes the cause of the finding.
- Keep behaviour and public names; change other files only when the fix needs it.
- Do not silence the analyzer (no noqa, type: ignore, pyright: ignore, disabled rules)
  unless there is no real fix; then say why.
- Do not run commands, install packages, or touch unrelated code.
- The analyzer checks the copy again after you finish; only a change that removes the
  finding and brings no new error reaches the project.
- Finish with one short sentence describing the change.
"""


@dataclass(frozen=True, slots=True)
class PromptText:
    stable: str
    tail: str

    @property
    def text(self) -> str:
        return self.stable + self.tail

    def info(self, policy: str, hits: int, misses: int) -> FixPrompt:
        stable, tail = self.stable.encode(), self.tail.encode()
        return FixPrompt(stable_hash=hashlib.sha256(stable).hexdigest()[:16],
                         stable_bytes=len(stable), tail_hash=hashlib.sha256(tail).hexdigest()[:16],
                         tail_bytes=len(tail), policy=policy, local_hits=hits,
                         local_misses=misses)


def project_section(paths: list[str]) -> str:
    """The top folders of the indexed files: enough to place a file, the same for a batch."""
    folders = sorted({path.split("/")[0] for path in paths if "/" in path})[:_FOLDERS]
    return "\n## Project\nTop folders of the indexed files: " + (", ".join(folders) or "none") \
        + "\n"


def module_section(path: str, links: tuple[LinkItem, ...], symbols: tuple[SymbolItem, ...]) -> str:
    """What the index knows about the file: imports, importers, outline."""
    uses = sorted({item.path for item in links if item.direction == "out"})[:_LINKS]
    users = sorted({item.path for item in links if item.direction == "in"})[:_LINKS]
    parts = [f"\n## File {path}"]
    if uses:
        parts += ["Imports (from the project index):", *uses]
    if users:
        parts += ["Imported by:", *users]
    if symbols:
        parts.append("Outline:")
        parts += [f"- {item.kind} {item.name} (lines {item.line_start}-{item.line_end})"
                  for item in symbols[:_SYMBOLS]]
    return "\n".join(parts) + "\n"


def build_prompt(
    target: FixTarget, copy: Path, line: int, symbols: tuple[SymbolItem, ...],
    project: str, module: str,
) -> PromptText:
    holder = next((item for item in reversed(symbols)
                   if item.line_start <= line <= item.line_end), None)
    tail = [
        "\n## Finding",
        f"Analyzer: {target.extension_id}/{target.check_id}",
        f"Rule: {target.rule} ({target.severity})",
        f"Place: {target.path}:{line}",
        f"Message: {target.message}",
    ]
    if holder is not None:
        place = f"lines {holder.line_start}-{holder.line_end}"
        tail.append(f"Inside: {holder.kind} {holder.name} ({place})")
    tail += ["", "Source around the place:", "```", _excerpt(copy / target.path, line), "```",
             "", "Fix this finding now."]
    return PromptText(_SYSTEM + project + module, "\n".join(tail) + "\n")


def _excerpt(path: Path, line: int) -> str:
    try:
        lines = path.read_text("utf-8", "replace").splitlines()
    except OSError:
        return "(the file could not be read)"
    start, end = max(1, line - _AROUND), min(len(lines), line + _AROUND)
    return "\n".join(f"{number:>5}{'>' if number == line else ' '} {lines[number - 1]}"
                     for number in range(start, end + 1))
