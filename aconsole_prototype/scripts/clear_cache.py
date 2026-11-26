"""Remove tool caches at application start and stop."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

_SKIP = {".git", ".venv", "node_modules", "pack", "data"}
_CACHE_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".hypothesis",
    ".import_linter_cache",
    ".mypy_cache",
    ".pyright",
    ".tox",
    ".nox",
    "htmlcov",
    ".cache",
}


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def find_cache(root: Path) -> tuple[Path, ...]:
    found: list[Path] = []
    for dirpath, dirnames, filenames in root.walk():
        current = Path(dirpath)
        kept: list[str] = []
        for name in dirnames:
            path = current / name
            if name == "node_modules":
                vite_cache = path / ".vite"
                if vite_cache.is_dir():
                    found.append(vite_cache)
                continue
            if name in _SKIP:
                continue
            if name in _CACHE_DIRS:
                found.append(path)
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            coverage = name == ".coverage" or name.startswith(".coverage.")
            if name.endswith((".pyc", ".pyo")) or coverage:
                found.append(current / name)
    return tuple(found)


def clear_cache(root: Path | None = None) -> tuple[Path, ...]:
    base = root if root is not None else repo_root()
    removed: list[Path] = []
    for path in find_cache(base):
        if not path.exists():
            continue
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        removed.append(path)
    return tuple(removed)


def run(mode: str) -> int:
    if mode not in {"start", "stop"}:
        print("usage: clear_cache.py [start|stop]", file=sys.stderr)
        return 2
    root = repo_root()
    found = find_cache(root)
    if not found:
        return 0
    if mode == "start":
        print(f"cache: found {len(found)}, removing")
    removed = clear_cache(root)
    print(f"cache: removed {len(removed)} ({mode})")
    for path in removed:
        print(path.relative_to(root))
    return 0


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "stop"
    return run(mode)


if __name__ == "__main__":
    raise SystemExit(main())
