"""Commands of the page and its browser extension for the questions of a project.

``web.claim`` gives at most one question for one attempt, ``web.delivery``
carries what the extension saw, ``web.resolve`` a decision of a person and
``web.import`` an answer with its receipt.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Awaitable, Callable
from typing import final

from application.use_cases.read_app_snapshot import Principal
from application.use_cases.web_question_dto import WebQuestion
from application.use_cases.web_report import on_site
from bootstrap.browser_errors import invalid
from bootstrap.browser_projects import BrowserProjects
from bootstrap.settings_lease import SettingsLease
from bootstrap.web_compose import Compose, ours
from bootstrap.web_delivery_coordinator import coordinator
from bootstrap.web_queue import claim, deliver, recover, resolve
from bootstrap.web_work import WebWork, note_answer
from contracts import web_dto as dto
from contracts import web_queue_dto as queue_dto
from infrastructure.persistence import web_import_store as imports
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence import web_task_store as store
from infrastructure.persistence.project_db_registry import ProjectResources
from presentation.transport.rpc_router import RpcRouter

type Answered = Callable[[Principal, dto.WebTaskView], Awaitable[None]]
"""Told after every saved answer; the Concepts tab works on the answers of its dialogs."""
type State = Callable[..., dto.WebState]
_REPLY = re.compile(r"[\w.-]{0,80}", re.ASCII)
_ID = re.compile(r"[\w.-]{1,80}", re.ASCII)


# States, reasons and ids only: never the text of a question, an answer or a file.
_LOG = logging.getLogger(__name__)


@final
class WebQueueRpc:
    def __init__(
        self, projects: BrowserProjects, settings: SettingsLease, state: State,
        answered: Answered | None, work: WebWork,
    ) -> None:
        self.projects = projects
        self._coordinator = coordinator(settings)
        self._state = state
        self.answered = answered
        self._work = work
        self.saved: imports.Saved | None = None
        """Runs in the transaction that saves an answer: the Concepts tab notes its work."""
        self.compose: Compose | None = None
        self.prepare: Callable[[Principal], Awaitable[None]] | None = None
        """Runs before a claim: answers saved but not worked on yet are finished first."""

    def register(self, router: RpcRouter) -> None:
        router.register("web.claim", queue_dto.WebClaimParams, self.claim)
        router.register("web.delivery", queue_dto.WebDeliveryParams, self.delivery)
        router.register("web.resolve", queue_dto.WebResolveParams, self.resolve)
        router.register("web.import", dto.WebImportParams, self.import_answer)

    async def claim(self, principal: Principal, raw: object) -> queue_dto.WebClaim:
        if not isinstance(raw, queue_dto.WebClaimParams) or not _ID.fullmatch(raw.instance):
            raise invalid("Неверный запрос задания.")
        if raw.protocol != dto.WEB_PROTOCOL:
            return queue_dto.WebClaim(reason="protocol_outdated")
        if self.prepare is not None:
            await self.prepare(principal)
        if await self._work.recover(principal):
            self._notice(principal)
        # Leases and unconfirmed clicks that ran out change what the pages show: say so.
        await self.recover(principal)
        resources = await self._open(principal)
        found = await claim(resources, self._coordinator, raw.instance, self.compose,
                            await self._work.compose(principal))
        if found is not None:
            _LOG.info("web claim project=%s task=%s question=%s attempt=%s", principal.project_id,
                      found.task_id, found.question_id, found.attempt_id)
            self._notice(principal)
        return queue_dto.WebClaim(job=found)

    async def delivery(self, principal: Principal, raw: object) -> queue_dto.WebDelivery:
        if not isinstance(raw, queue_dto.WebDeliveryParams):
            raise invalid("Неверное событие.")
        resources = await self._open(principal)
        result = await deliver(resources, self._coordinator, raw)
        if raw.event != "renew":
            _LOG.info("web delivery project=%s task=%s question=%s attempt=%s event=%s state=%s "
                      + "granted=%s reason=%s", principal.project_id, raw.task_id, raw.question_id,
                      raw.attempt_id, raw.event, result.state, result.granted,
                      raw.reason or result.reason)
            self._notice(principal)
        return result

    async def resolve(self, principal: Principal, raw: object) -> dto.WebState:
        if not isinstance(raw, queue_dto.WebResolveParams):
            raise invalid("Неверное решение.")
        resources = await self._open(principal)
        task = task_of(resources, raw.task_id)
        if raw.action == "send_manually" and task.head_state == "queued" and ours(task):
            # The person copies the text now, so it must hold everything said until now.
            compose = await self._work.compose(principal)
            await resources.writer.submit(
                lambda connection: _prepare(connection, compose, task, raw.question_id))
        state = await resolve(resources, self._coordinator, raw)
        _LOG.info("web resolve project=%s task=%s question=%s action=%s state=%s",
                  principal.project_id, raw.task_id, raw.question_id, raw.action, state)
        self._notice(principal)
        return self._state(principal, resources, raw.task_id)

    async def import_answer(self, principal: Principal, raw: object) -> dto.WebState:
        if not isinstance(raw, dto.WebImportParams):
            raise invalid("Неверный ответ.")
        text, link = raw.text.strip(), raw.session_url.strip()
        if not text or "\0" in text:
            raise invalid("Вставьте текст ответа.")
        if not _REPLY.fullmatch(raw.reply_id) or not _REPLY.fullmatch(raw.attempt_id):
            raise invalid("Неверный номер ответа.")
        resources = await self._open(principal)
        task = task_of(resources, raw.task_id)
        provider = self._coordinator.catalog.providers.get(task.provider_id)
        if link and (provider is None or not on_site(link, provider.hosts)):
            raise invalid("Ссылка на диалог должна вести на сайт этой платформы.")
        answer = imports.Answer(raw.task_id, raw.question_id, raw.attempt_id, raw.reply_id, text,
                                raw.sources, link, raw.history_only)
        also = self.saved

        def saved(connection: sqlite3.Connection, asked: WebQuestion, message: str) -> None:
            note_answer(connection, asked, message)
            if also is not None:
                also(connection, asked, message)

        receipt = await resources.writer.submit(
            lambda connection: imports.import_answer(connection, answer, saved))
        if self.answered is not None:
            await self.answered(principal, task)
        _ = await self._work.recover(principal)
        # Other panels and windows of the project show the answer too.
        self._notice(principal)
        return self._state(principal, resources, task.task_id, receipt=receipt)

    async def recover(self, principal: Principal) -> None:
        if await recover(await self._open(principal)):
            self._notice(principal)

    async def _open(self, principal: Principal) -> ProjectResources:
        space = self.projects.entry(principal).workspace
        return await space.projects.activate(space.project_id, principal)

    def _notice(self, principal: Principal) -> None:
        _ = self.projects.entry(principal).workspace.web_notice()


def _prepare(
    connection: sqlite3.Connection, compose: Compose, task: dto.WebTaskView, question_id: str,
) -> None:
    question = questions.find(connection, task.task_id, question_id)
    if question is not None and question.state == "queued":
        _ = compose(connection, task, question)


def task_of(resources: ProjectResources, task_id: str) -> dto.WebTaskView:
    with resources.reads.connection() as connection:
        task = store.find_task(connection, task_id)
    if task is None:
        raise invalid("Этот диалог удалён.")
    return task
