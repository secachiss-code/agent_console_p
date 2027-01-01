"""Run what a web model asked for in a dialog of a person. Every tool only reads."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import msgspec

from application.context.secret_redactor import redact_export
from application.use_cases.read_project_state import ReadProjectState
from contracts.project_state_dto import FindingsQuery
from contracts.web_dto import WebSkill
from core.errors.aconsole_error import AconsoleError
from core.tools.json_text_parser import JsonValue
from infrastructure.persistence.code_index_reads import line_hits
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.web_thread_store import unseen
from infrastructure.web.project_files import Found, list_files, read_file

_LIMIT = 30_000


@dataclass(frozen=True, slots=True)
class WebTools:
    """The project as the models of one conversation see it."""

    resources: ProjectResources
    root: Path
    read: ReadProjectState
    skills: Mapping[str, WebSkill]
    sites: Mapping[str, str]
    task_id: str

    async def run(self, tool: str, args: dict[str, JsonValue]) -> tuple[str, Found]:
        """``done`` or ``failed`` with the text for the model."""
        try:
            found = await self._run(tool, args)
        except FileNotFoundError:
            return "failed", Found("Такого файла или папки нет. Посмотрите project_tree.")
        except (AconsoleError, OSError, ValueError, msgspec.ValidationError) as error:
            return "failed", Found(str(getattr(error, "message", "") or error)[:2000])
        text = found.text
        if len(text) > _LIMIT:
            text = f"{text[:_LIMIT]}\n…(обрезано: запросите меньшую часть)"
        return "done", found._replace(text=text)

    async def _run(self, tool: str, args: dict[str, JsonValue]) -> Found:
        if tool == "file_read":
            return await asyncio.to_thread(read_file, self.root, _text(args, "path"),
                                           _number(args, "start"), _number(args, "end"))
        if tool == "project_tree":
            return Found(await asyncio.to_thread(list_files, self.root, _text(args, "path")))
        if tool == "code_search":
            return Found(await asyncio.to_thread(self._search, _text(args, "query").strip()))
        if tool == "project_status":
            return Found(msgspec.json.encode(await self.read.status(None)).decode())
        if tool == "project_findings":
            return Found(msgspec.json.encode(await self.read.findings(None, FindingsQuery(
                path=_text(args, "path"), limit=30))).decode())
        if tool == "skill_read":
            skill = self.skills.get(_text(args, "name"))
            if skill is None:
                names = ", ".join(self.skills) or "ни одного"
                raise ValueError(f"Нет такого скилла. Есть: {names}")
            return Found(skill.body)
        return Found(await asyncio.to_thread(
            self._history, _text(args, "query").strip().casefold()))

    def _search(self, query: str) -> str:
        if len(query) < 2:
            raise ValueError("Запрос короче двух знаков.")
        with self.resources.reads.connection() as connection:
            hits = line_hits(connection, self.resources.project_id, query, 60)
        lines = "\n".join(f"{hit['path']}:{hit['line']}: {hit['content_snippet']}" for hit in hits)
        return redact_export((lines,), ()).fields[0] or "Ничего не найдено."

    def _history(self, query: str) -> str:
        with self.resources.reads.connection() as connection:
            said = unseen(connection, self.task_id, -1, own=True)
        shown = [f"{'Пользователь' if item.role == 'question' else self.sites.get(
            item.provider_id, item.provider_id)}:\n{item.text}" for item in said
            if item.turn != "tool_results" or item.role == "answer"]
        # The latest messages matter most when all of them do not fit.
        found = [item for item in reversed(shown) if query in item.casefold()]
        return "\n\n---\n\n".join(found) or "Таких сообщений нет."


def _text(args: dict[str, JsonValue], key: str) -> str:
    value = args.get(key, "")
    if not isinstance(value, str):
        raise ValueError(f"{key} должен быть строкой.")
    return value


def _number(args: dict[str, JsonValue], key: str) -> int:
    value = args.get(key, 0)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0
