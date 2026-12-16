"""Run one read of a web model working on a concept.

Reads answer at once; ``concept_read`` shows the revision the model was given
with the question it answers. Changes wait for a person in ``concept_decisions``.
Every result is plain text for the next question of the dialog.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import msgspec

from application.use_cases.concept_revision import ConceptRevision
from application.use_cases.read_app_snapshot import Principal
from application.use_cases.read_project_state import ReadProjectState
from contracts.project_state_dto import FindingsQuery
from core.errors.aconsole_error import AconsoleError
from core.tools.json_text_parser import JsonValue
from infrastructure.index.project_root import ProjectRoot
from infrastructure.persistence import concept_work_store as store
from infrastructure.persistence.project_db_registry import ProjectResources

_LIMIT = 20_000
_FILE_BYTES = 512 * 1024
_LINES = 400


@dataclass(frozen=True, slots=True)
class ConceptPlace:
    """Where the tools of one concept work."""

    principal: Principal
    slug: str
    resources: ProjectResources
    root: Path
    read: ReadProjectState

    async def run(
        self, tool: str, args: dict[str, JsonValue], base: int = 0,
    ) -> tuple[str, str, str]:
        """``(state, text, kind)``: ``done`` or ``failed``; ``kind`` ``file`` for file text."""
        try:
            text = await self._run(tool, args, base)
        except (AconsoleError, OSError, ValueError, msgspec.ValidationError) as error:
            message = error.message if isinstance(error, AconsoleError) else str(error)
            return "failed", message[:_LIMIT], ""
        kind = "file" if tool == "file_read" else ""
        return "done", text if len(text) <= _LIMIT else f"{text[:_LIMIT]}\n…(обрезано)", kind

    async def _run(self, tool: str, args: dict[str, JsonValue], base: int) -> str:
        if tool == "concept_read":
            saved = self.concept(base)
            return f"Ревизия {saved.revision_num}\n\n{saved.body.markdown_content}"
        if tool == "project_status":
            return _json(await self.read.status(None))
        if tool == "project_findings":
            return _json(await self.read.findings(None, FindingsQuery(
                path=text_arg(args, "path"), limit=30)))
        if tool == "project_tree":
            with self.resources.reads.connection() as connection:
                paths = store.project_paths(connection, text_arg(args, "path"), _LINES + 1)
            more = "\n…(есть ещё файлы: сузьте путь)" if len(paths) > _LINES else ""
            return "\n".join(paths[:_LINES]) + more if paths else "Файлов нет."
        if tool == "file_read":
            return self._file(args)
        raise ValueError(f"Нет такого инструмента: {tool}")

    def concept(self, revision: int = 0) -> ConceptRevision:
        """``revision`` 0 is the current one."""
        with self.resources.reads.connection() as connection:
            saved = store.read_concept(connection, self.principal.project_id, self.slug,
                                       revision)
        if saved is None:
            raise ValueError("Концепция удалена.")
        return saved

    def _file(self, args: dict[str, JsonValue]) -> str:
        with self.resources.reads.connection() as connection:
            if not store.files_allowed(connection, self.slug):
                raise ValueError("Человек не разрешил читать файлы проекта для этой концепции.")
        path = text_arg(args, "path").strip("/")
        data = ProjectRoot(self.root).read(path, _FILE_BYTES)
        lines = data[:_FILE_BYTES].decode("utf-8", "replace").splitlines()
        start = max(1, _number(args, "start", 1))
        end = min(len(lines), _number(args, "end", start + _LINES - 1), start + _LINES - 1)
        body = "\n".join(f"{index}: {lines[index - 1]}" for index in range(start, end + 1))
        return f"{path}, строки {start}–{end} из {len(lines)}\n{body}"


def text_arg(args: dict[str, JsonValue], key: str) -> str:
    value = args.get(key, "")
    if not isinstance(value, str):
        raise ValueError(f"{key} должен быть строкой.")
    return value


def texts_arg(args: dict[str, JsonValue], key: str) -> tuple[str, ...]:
    value = args.get(key, [])
    if not isinstance(value, list):
        raise ValueError(f"{key} должен быть списком строк.")
    texts = tuple(item for item in value if isinstance(item, str))
    if len(texts) != len(value):
        raise ValueError(f"{key} должен быть списком строк.")
    return texts


def _number(args: dict[str, JsonValue], key: str, default: int) -> int:
    value = args.get(key, default)
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _json(value: object) -> str:
    return msgspec.json.encode(value).decode()
