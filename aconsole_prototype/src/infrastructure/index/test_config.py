"""Read the folders a project's test tool is configured with."""

from __future__ import annotations

import asyncio
import configparser
import tomllib
from pathlib import Path

from domain.analysis.code_facts_dto import RoleHints
from infrastructure.persistence.code_facts_store import reclassify, role_hints
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


async def load_hints(
    root: Path, writer: SqliteWriterThread, previous: RoleHints | None,
) -> RoleHints:
    """Hints of one index pass; new ones reclassify the files saved before."""
    roots = await asyncio.to_thread(test_roots, root)
    hints = await writer.submit(lambda connection: role_hints(connection, roots))
    if hints != previous:
        _ = await writer.submit(lambda connection: reclassify(connection, hints))
    return hints


def test_roots(root: Path) -> tuple[str, ...]:
    """``testpaths`` of pytest from ``pyproject.toml``, ``pytest.ini`` or ``setup.cfg``."""
    found: list[str] = []
    for config in sorted(root.glob("*/pyproject.toml")) + [root / "pyproject.toml"]:
        prefix = config.parent.relative_to(root).as_posix()
        for path in _pyproject(config):
            found.append(path if prefix == "." else f"{prefix}/{path}")
    for name, section in (("pytest.ini", "pytest"), ("setup.cfg", "tool:pytest")):
        found.extend(_ini(root / name, section))
    return tuple(dict.fromkeys(path.strip("./") for path in found if path.strip("./")))


def _pyproject(path: Path) -> list[str]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    found: object = data
    for key in ("tool", "pytest", "ini_options", "testpaths"):
        found = found.get(key) if isinstance(found, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return [str(item) for item in found] if isinstance(found, list) else []  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


def _ini(path: Path, section: str) -> list[str]:
    parser = configparser.ConfigParser()
    try:
        _ = parser.read(path, encoding="utf-8")
    except (OSError, configparser.Error):
        return []
    return parser.get(section, "testpaths", fallback="").split()
