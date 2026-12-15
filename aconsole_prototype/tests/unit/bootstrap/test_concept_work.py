"""A web model works on a concept: reads by itself, changes and a plan after a person."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import final

import pytest
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.use_cases.concept_tool_text import RESULTS
from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_web_rpc import WebRpc
from bootstrap.concept_rpc import ConceptRpc
from contracts import concept_dto as dto
from contracts import web_dto
from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence.workspace_panel_reads import plans
from infrastructure.web.companion_folder import CompanionFolder

pytestmark = pytest.mark.thread_unsafe


@final
class _Browser:
    def obstacle(self) -> str:
        return ""

    async def open(self, url: str) -> None:
        raise AssertionError(url)


def test_model_reads_proposes_and_a_person_applies(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            config = AppConfig(settings_path=tmp_path / "data" / "settings.db")
            projects = BrowserProjects(config, rig.settings, BrowserAccess("local"),
                                       lambda _project, _root, _epoch: rig.space)
            entry = await projects.open(rig.root)
            who = Principal(rig.project, "local", epoch=entry.epoch)
            concepts = ConceptRpc(projects, rig.settings)
            web = WebRpc(projects, rig.settings, _Browser(), lambda: "", CompanionFolder(None),
                         concepts.answered)
            _ = (rig.root / "app.py").write_text("print(1)\n", encoding="utf-8")

            assert (await concepts.read(who, dto.ConceptReadParams())).selected is None
            state = await concepts.save(who, dto.ConceptSaveParams(
                title="Кэш", markdown="## Цель\n\nБыстрее."))
            slug = state.selected
            assert slug is not None and state.current == 1
            with pytest.raises(AconsoleError, match="автоматическую|автоматически"):
                _ = await concepts.ask(who, dto.ConceptAskParams(
                    slug=slug, text="Дополни", provider_id="perplexity"))

            state = await concepts.ask(who, dto.ConceptAskParams(
                slug=slug, text="Дополни риски", provider_id="gemini"))
            dialog = state.dialog
            assert dialog is not None and [m.text for m in state.messages] == ["Дополни риски"]
            jobs = (await web.pending(who, None)).jobs
            assert len(jobs) == 1 and "```aconsole" in jobs[0].prompt
            assert "Быстрее." in jobs[0].prompt

            async def answer(text: str, reply: str) -> dto.ConceptState:
                _ = await web.open(who, web_dto.WebOpenParams(task_id=dialog, companion=True))
                _ = await web.import_answer(who, web_dto.WebImportParams(
                    task_id=dialog, text=text, reply_id=reply))
                return await concepts.read(who, dto.ConceptReadParams(slug=slug))

            state = await answer('```aconsole\n{"tool": "concept_read"}\n```\n\n```aconsole\n'
                                 + '{"tool": "concept_section", "heading": "Риски", '
                                 + '"markdown": "Устаревание."}\n```', "r1")
            assert [(c.tool, c.state) for c in state.calls] == [
                ("concept_read", "done"), ("concept_section", "pending")]
            assert "Быстрее." in state.calls[0].result
            assert state.messages[-1].role == "answer"

            pending = state.calls[1].call_id
            state = await concepts.decide(who, dto.ConceptDecideParams(call_id=pending, apply=True))
            assert state.current == 2 and state.markdown.endswith("## Риски\n\nУстаревание.\n")
            assert state.messages[-1].text.startswith(RESULTS)
            assert len((await web.pending(who, None)).jobs) == 1
            with pytest.raises(AconsoleError, match="уже решено"):
                _ = await concepts.decide(who, dto.ConceptDecideParams(
                    call_id=pending, apply=True))

            state = await answer('{"tool": "file_read", "path": "app.py"}', "r2")
            assert state.calls[-1].state == "failed"
            assert "не разрешил" in state.calls[-1].result
            _ = await concepts.configure(who, dto.ConceptConfigureParams(slug=slug, files=True))
            state = await answer('{"tool": "file_read", "path": "app.py"}\n'
                                 + '{"tool": "plan_draft", "title": "Кэш", "nodes": ['
                                 + '{"key": "a", "title": "Слой", "paths": ["app.py"]},'
                                 + '{"key": "b", "title": "Тесты", "after": ["a"]}]}', "r3")
            assert [c.state for c in state.calls[-2:]] == ["done", "pending"]
            assert "1: print(1)" in state.calls[-2].result
            state = await concepts.decide(who, dto.ConceptDecideParams(
                call_id=state.calls[-1].call_id, apply=True))
            assert "Черновик плана" in state.calls[-1].result
            resources = await rig.space.projects.activate(rig.project, who)
            with resources.reads.connection() as connection:
                made = plans(connection, rig.project, None)
            assert len(made["choices"]) == 1  # pyright: ignore[reportArgumentType]

            state = await concepts.ask(who, dto.ConceptAskParams(
                slug=slug, text="Спасибо", dialog=dialog))
            assert state.messages[-1].text.endswith("Спасибо")
            state = await concepts.delete(who, dto.ConceptRefParams(slug=slug))
            assert state.selected is None and (await web.list(who, None)).tasks == ()

    asyncio.run(scenario())
