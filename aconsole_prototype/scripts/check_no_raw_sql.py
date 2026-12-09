from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

_SQL_STARTS = ("select", "insert", "update", "delete", "with", "pragma")
_CALLS = {"execute", "executemany", "executescript"}
_SQL_RECEIVERS = {"conn", "connection", "cur", "cursor", "db", "engine", "sqlite"}


def main() -> int:
    root = Path(__file__).resolve().parents[1] / "src"
    findings = find_sql(root)
    if findings:
        print("\n".join(findings))
        return 1
    return 0


def find_sql(root: Path) -> list[str]:
    findings: list[str] = []
    blocked = root / "presentation" / "client"
    paths: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        if current == blocked or blocked in current.parents:
            dirnames.clear()
            continue
        dirnames[:] = [name for name in dirnames if name not in {"__pycache__", "node_modules"}]
        paths.extend(current / name for name in filenames if name.endswith(".py"))
    for path in sorted(paths):
        if "persistence" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        rel = path.relative_to(root).as_posix()
        docstrings = {
            node.body[0].value
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _is_sql_call(node):
                findings.append(f"{rel}:{node.lineno}: RAW_SQL call")
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and node not in docstrings
            ):
                if _looks_like_sql(node.value):
                    findings.append(f"{rel}:{node.lineno}: RAW_SQL literal")
    return findings


def _is_sql_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Attribute) and func.attr in _CALLS:
        receiver = func.value
        if isinstance(receiver, ast.Name):
            return receiver.id in _SQL_RECEIVERS
        if isinstance(receiver, ast.Attribute):
            return receiver.attr.lstrip("_") in _SQL_RECEIVERS
    return False


def _looks_like_sql(value: str) -> bool:
    head = value.strip().lower()
    return any(
        head.startswith(prefix + " ") or head.startswith(prefix + "\n") for prefix in _SQL_STARTS
    )


if __name__ == "__main__":
    sys.exit(main())
