"""Run one tool call of a web model working on a concept.

Reads answer at once. Changes reach here only after a person applied them.
Every result is plain text for the next question of the dialog.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from pathlib import Path
from time import time_ns

import msgspec

from application.use_cases.concept_revision import ConceptRevision
from application.use_cases.concept_tool_text import replace_section
from application.use_cases.draft_graph_dto import DraftEdge, DraftGraph, DraftNode
from application.use_cases.read_app_snapshot import Principal
from application.use_cases.read_project_state import ReadProjectState
from application.use_cases.save_draft_plan import SaveDraftPlan
from contracts.project_state_dto import FindingsQuery
from core.errors.aconsole_error import AconsoleError
from core.tools.json_text_parser import JsonValue
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_topology import PlanTopology
from infrastructure.index.project_root import ProjectRoot
from infrastructure.persistence import concept_work_store as store
from infrastructure.persistence.plan_draft_uow import SqlitePlanDraftUnitOfWork
from infrastructure.persistence.plan_writer import save_plan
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

    async def run(self, tool: str, args: dict[str, JsonValue]) -> tuple[str, str]:
        """``(state, text)``: ``done`` or ``failed``."""
        try:
            text = await self._run(tool, args)
        except (AconsoleError, OSError, ValueError, msgspec.ValidationError) as error:
            message = error.message if isinstance(error, AconsoleError) else str(error)
            return "failed", message[:_LIMIT]
        return "done", text if len(text) <= _LIMIT else f"{text[:_LIMIT]}\n…(обрезано)"

    async def _run(self, tool: str, args: dict[str, JsonValue]) -> str:
        if tool == "concept_read":
            saved = self._concept()
            return f"Ревизия {saved.revision_num}\n\n{saved.body.markdown_content}"
        if tool == "project_status":
            return _json(await self.read.status(None))
        if tool == "project_findings":
            return _json(await self.read.findings(None, FindingsQuery(
                path=_text(args, "path"), limit=30)))
        if tool == "project_tree":
            with self.resources.reads.connection() as connection:
                paths = store.project_paths(connection, _text(args, "path"), _LINES + 1)
            more = "\n…(есть ещё файлы: сузьте путь)" if len(paths) > _LINES else ""
            return "\n".join(paths[:_LINES]) + more if paths else "Файлов нет."
        if tool == "file_read":
            return self._file(args)
        if tool in ("concept_write", "concept_section"):
            return await self._write(tool, args)
        if tool == "plan_draft":
            return await self._plan(args)
        raise ValueError(f"Нет такого инструмента: {tool}")

    def _concept(self) -> ConceptRevision:
        with self.resources.reads.connection() as connection:
            saved = store.read_concept(connection, self.principal.project_id, self.slug)
        if saved is None:
            raise ValueError("Концепция удалена.")
        return saved

    def _file(self, args: dict[str, JsonValue]) -> str:
        with self.resources.reads.connection() as connection:
            if not store.files_allowed(connection, self.slug):
                raise ValueError("Человек не разрешил читать файлы проекта для этой концепции.")
        path = _text(args, "path").strip("/")
        data = ProjectRoot(self.root).read(path, _FILE_BYTES)
        lines = data[:_FILE_BYTES].decode("utf-8", "replace").splitlines()
        start = max(1, _number(args, "start", 1))
        end = min(len(lines), _number(args, "end", start + _LINES - 1), start + _LINES - 1)
        body = "\n".join(f"{index}: {lines[index - 1]}" for index in range(start, end + 1))
        return f"{path}, строки {start}–{end} из {len(lines)}\n{body}"

    async def _write(self, tool: str, args: dict[str, JsonValue]) -> str:
        saved = self._concept()
        markdown = _text(args, "markdown")
        if tool == "concept_section":
            heading = _text(args, "heading")
            if not heading.strip():
                raise ValueError("Нужен heading.")
            markdown = replace_section(saved.body.markdown_content, heading, markdown)
            summary = f"Раздел «{heading.strip()}»"
        else:
            summary = _text(args, "summary") or "Новая версия от модели"
        if not markdown.strip():
            raise ValueError("Пустой текст.")
        number = await self.resources.writer.submit(lambda connection: store.save_concept(
            connection, self.principal.project_id, self.slug, saved.revision_num,
            saved.body.title, markdown, summary, "agent"))
        return f"Сохранена ревизия {number}."

    async def _plan(self, args: dict[str, JsonValue]) -> str:
        raw = args.get("nodes")
        if not isinstance(raw, list) or not raw:
            raise ValueError("Нужен список nodes.")
        nodes: list[DraftNode] = []
        edges: list[DraftEdge] = []
        for item in raw:
            if not isinstance(item, dict):
                raise ValueError("Каждый шаг — объект.")
            step = item
            key = _text(step, "key")
            nodes.append(DraftNode(key=key, level=0, paths=_texts(step, "paths"),
                                   title=_text(step, "title") or key,
                                   description=_text(step, "description") or None))
            edges.extend(DraftEdge(source_key=before, target_key=key)
                         for before in _texts(step, "after"))
        plan_id = f"plan_{secrets.token_hex(8)}"
        title = _text(args, "title") or self._concept().body.title
        now = time_ns() // 1_000_000
        empty = PlanAggregate(topology=PlanTopology(plan_id, title), nodes=(), edges=(),
                              project_id=self.principal.project_id, created_at_epoch_ms=now,
                              updated_at_epoch_ms=now)
        await self.resources.writer.submit(lambda connection: save_plan(connection, empty))
        receipt = await SaveDraftPlan(SqlitePlanDraftUnitOfWork(
            self.principal.project_id, self.resources.writer)).execute(
            self.principal, plan_id, f"concept-{secrets.token_hex(8)}", 0,
            DraftGraph(nodes=tuple(nodes), edges=tuple(edges), title=title))
        return (f"Черновик плана {receipt.plan_id}: шагов {len(nodes)}, связей {len(edges)}. "
                + "Человек утверждает его во вкладке Plan.")


def _text(args: dict[str, JsonValue], key: str) -> str:
    value = args.get(key, "")
    if not isinstance(value, str):
        raise ValueError(f"{key} должен быть строкой.")
    return value


def _texts(args: dict[str, JsonValue], key: str) -> tuple[str, ...]:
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
