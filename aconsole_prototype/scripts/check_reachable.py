"""Refuse Python modules that the daemon never loads.

Only tests may have called such a module for months while it looks alive to
every other check. A module counts as reachable when an import or a string
with its full name or file name leads to it from a root: the daemon, a script that is
started as a separate process, or a script of this folder.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOTS = (
    "bootstrap.daemon",
    "infrastructure.agents.approval_hook_script",
    "infrastructure.agents.claude_quota_statusline",
    "infrastructure.agents.dialog_worker",
    "infrastructure.agents.project_client_script",
    "infrastructure.persistence.migrations.settings.env",
    "infrastructure.persistence.migrations.state.env",
    "infrastructure.pty.local_terminal_child",
    "infrastructure.runtime.isolated_helper",
)


def main() -> int:
    source = Path(__file__).resolve().parents[1] / "src"
    found = unreachable(source)
    for path in found:
        print(f"{path.relative_to(source).as_posix()}: UNREACHABLE from the daemon")
    return 1 if found else 0


def unreachable(source: Path) -> list[Path]:
    modules = _modules(source)
    missing = [root for root in ROOTS if root not in modules]
    if missing:
        raise SystemExit(f"Unknown roots: {', '.join(missing)}")
    seen: set[str] = set()
    # Alembic finds revisions by their folder, not by an import.
    waiting = [*ROOTS, *(name for name, path in modules.items() if "versions" in path.parts)]
    for script in Path(__file__).parent.glob("*.py"):
        waiting.extend(_imports(script, modules) - set(ROOTS))
    while waiting:
        name = waiting.pop()
        if name in seen:
            continue
        seen.add(name)
        waiting.extend(_imports(modules[name], modules))
        package = name.rpartition(".")[0]
        if package in modules:
            waiting.append(package)
    # An empty package file holds no code.
    return sorted(path for name, path in modules.items()
                  if name not in seen and path.stat().st_size)


def _modules(source: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for path in source.rglob("*.py"):
        relative = path.relative_to(source)
        if relative.parts[:2] == ("presentation", "client"):
            continue
        parts = relative.with_suffix("").parts
        found[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return found


def _imports(path: Path, modules: dict[str, Path]) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            names.add(node.value)
            if node.value.endswith(".py"):
                names.update(name for name, item in modules.items() if item.name == node.value)
    return names & modules.keys()


if __name__ == "__main__":
    sys.exit(main())
