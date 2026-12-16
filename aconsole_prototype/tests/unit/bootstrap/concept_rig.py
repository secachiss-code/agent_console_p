"""The Concepts tab and the Web queue of one project, wired as the daemon wires them."""

from __future__ import annotations

import json
from pathlib import Path
from typing import final

from tests.unit.bootstrap.web_rig import claim, send, web_rpc
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_web_rpc import WebRpc
from bootstrap.concept_rpc import ConceptRpc
from contracts import concept_dto as dto
from contracts import web_dto
from contracts import web_queue_dto as queue_dto
from infrastructure.persistence.project_db_registry import ProjectResources


@final
class ConceptRig:
    def __init__(self, rig: WorkspaceRig, web: WebRpc, who: Principal) -> None:
        self.rig = rig
        self.web = web
        self.who = who
        self.concepts = ConceptRpc(web.queue.projects, rig.settings)
        self.concepts.attach(web.queue)

    @classmethod
    async def open(cls, rig: WorkspaceRig, tmp_path: Path) -> ConceptRig:
        web, who = await web_rpc(rig, tmp_path)
        return cls(rig, web, who)

    async def resources(self) -> ProjectResources:
        return await self.rig.space.projects.activate(self.rig.project, self.who)

    async def create(self, title: str, markdown: str) -> str:
        state = await self.concepts.doc.save(self.who, dto.ConceptSaveParams(
            title=title, markdown=markdown))
        assert state.selected is not None
        return state.selected

    async def read(self, slug: str, dialog: str = "") -> dto.ConceptState:
        return await self.concepts.read(self.who, dto.ConceptReadParams(slug=slug, dialog=dialog))

    async def ask(self, slug: str, text: str, dialog: str = "") -> dto.ConceptState:
        return await self.concepts.ask(self.who, dto.ConceptAskParams(
            slug=slug, text=text, dialog=dialog, provider_id="" if dialog else "gemini"))

    async def take(self) -> queue_dto.WebJob:
        job = await claim(self.web, self.who)
        assert job is not None
        return job

    async def answer(self, job: queue_dto.WebJob, text: str, reply: str) -> None:
        """The extension sends the claimed question and brings the answer back."""
        await send(self.web, self.who, job)
        _ = await self.web.queue.import_answer(self.who, web_dto.WebImportParams(
            task_id=job.task_id, question_id=job.question_id, attempt_id=job.attempt_id,
            text=text, reply_id=reply))

    async def decide(self, call_id: str, apply: bool) -> dto.ConceptState:
        return await self.concepts.decide(self.who, dto.ConceptDecideParams(
            call_id=call_id, apply=apply))


def block(tool: str, **args: object) -> str:
    return "```aconsole\n" + json.dumps({"tool": tool, **args}, ensure_ascii=False) + "\n```"
