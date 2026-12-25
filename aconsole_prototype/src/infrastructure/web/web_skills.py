"""Skills for web models: of AConsole, of the person and of the project.

A later source replaces a skill of the same name. A folder of a person or of a
project may hold anything, so a broken skill is left out instead of an error.
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping
from pathlib import Path

from msgspec import structs

from contracts.web_dto import WebSkill
from infrastructure.index.project_root import ProjectRoot
from infrastructure.web.web_catalog import read_skill

PROJECT_FOLDER = ".aconsole/skills"
_MAX_BYTES = 64 * 1024
_MAX_SKILLS = 100
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


def skills_folder() -> Path:
    """Skills of the person, for every project."""
    data = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(data) / "aconsole" / "web-skills"


def all_skills(
    built_in: Mapping[str, WebSkill], personal: Path | None, project: Path,
) -> dict[str, WebSkill]:
    found = dict(built_in)
    if personal is not None:
        found |= _folder(personal, personal, "", "personal")
    return found | _folder(project / PROJECT_FOLDER, project, f"{PROJECT_FOLDER}/", "project")


def save_skill(folder: Path, title: str, description: str, text: str) -> str:
    """Write a skill of the person and return its name."""
    title, description = " ".join(title.split()), " ".join(description.split())
    if not title or not description or not text.strip():
        raise ValueError("Заполните название, описание и текст скилла.")
    name = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48]
    if not name or not title.isascii():
        name = f"skill-{hashlib.sha256(title.lower().encode()).hexdigest()[:8]}"
    raw = f"---\nname: {name}\ndescription: {description}\n---\n\n# {title}\n\n{text.strip()}\n"
    if len(raw.encode()) > _MAX_BYTES:
        raise ValueError("Скилл длиннее 64 КБ.")
    target = folder / name
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    fresh = target / "SKILL.md.new"
    _ = fresh.write_text(raw, encoding="utf-8")
    _ = fresh.replace(target / "SKILL.md")
    return name


def _folder(folder: Path, root: Path, prefix: str, origin: str) -> dict[str, WebSkill]:
    found: dict[str, WebSkill] = {}
    try:
        names = sorted(item.name for item in folder.iterdir() if _NAME.fullmatch(item.name))
        # Links are refused: a skill of a project must not carry a file from outside it.
        files = ProjectRoot(root)
    except OSError:
        return found
    for name in names[:_MAX_SKILLS]:
        try:
            raw = files.read(f"{prefix}{name}/SKILL.md", _MAX_BYTES)
            if len(raw) <= _MAX_BYTES:
                found[name] = structs.replace(read_skill(raw, name), origin=origin)
        except (OSError, ValueError, KeyError):
            continue
    return found
