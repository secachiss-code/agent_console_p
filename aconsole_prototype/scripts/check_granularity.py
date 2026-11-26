from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

MAX_LINES = 200
_MULTI_OK = ("_enums.py", "_dto.py", "_protocol.py")
_FORBIDDEN_NAMES = {"Any", "cast"}


def main() -> int:
    root = Path(__file__).resolve().parents[1] / "src"
    findings: list[str] = []
    for path in python_files(root):
        findings.extend(check_file(path, root))
    if findings:
        print("\n".join(findings))
        return 1
    return 0


def python_files(root: Path) -> list[Path]:
    blocked = root / "presentation" / "client"
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        if current == blocked or blocked in current.parents:
            dirnames.clear()
            continue
        dirnames[:] = [name for name in dirnames if name not in {"__pycache__", "node_modules"}]
        found.extend(current / name for name in filenames if name.endswith(".py"))
    return sorted(found)


def check_file(path: Path, root: Path) -> list[str]:
    rel = path.relative_to(root).as_posix()
    text = path.read_text(encoding="utf-8")
    findings: list[str] = []
    line_count = len(text.splitlines())
    if line_count > MAX_LINES:
        findings.append(f"{rel}: MAX_FILE_LINES {line_count} > {MAX_LINES}")
    try:
        tree = ast.parse(text)
    except SyntaxError as err:
        findings.append(f"{rel}:{err.lineno}: SYNTAX_ERROR {err.msg}")
        return findings
    if not rel.endswith(_MULTI_OK):
        public = [
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef) and not node.name.startswith("_")
        ]
        if len(public) > 1:
            names = ", ".join(node.name for node in public)
            findings.append(f"{rel}:{public[1].lineno}: ONE_CLASS_PER_FILE {names}")
    findings.extend(_banned(rel, tree))
    return findings


def _banned(rel: str, tree: ast.AST) -> list[str]:
    findings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.names:
            for alias in node.names:
                if alias.name in _FORBIDDEN_NAMES:
                    findings.append(f"{rel}:{node.lineno}: FORBIDDEN {alias.name}")
        if isinstance(node, ast.Attribute) and node.attr in _FORBIDDEN_NAMES:
            findings.append(f"{rel}:{node.lineno}: FORBIDDEN {node.attr}")
        if isinstance(node, ast.Name) and node.id in _FORBIDDEN_NAMES:
            findings.append(f"{rel}:{node.lineno}: FORBIDDEN {node.id}")
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "cast"
        ):
            findings.append(f"{rel}:{node.lineno}: FORBIDDEN cast")
    return findings


if __name__ == "__main__":
    sys.exit(main())
