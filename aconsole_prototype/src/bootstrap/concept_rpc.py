"""Browser commands of the Concepts tab: the document and the work of a web model on it."""

from __future__ import annotations

import sqlite3
from typing import final

from msgspec import structs

from application.use_cases.read_app_snapshot import Principal
from application.use_cases.web_question_dto import NewQuestion, digest
from bootstrap.browser_errors import invalid
from bootstrap.browser_projects import BrowserProjects
from bootstrap.concept_answers import note_job, work
from bootstrap.concept_decisions import decide
from bootstrap.concept_doc_rpc import ConceptDocRpc
from bootstrap.concept_state import concept_state
from bootstrap.concept_tools import ConceptPlace
from bootstrap.concept_turns import ORIGIN, compose, go_on
from bootstrap.settings_lease import SettingsLease
from bootstrap.web_delivery_coordinator import coordinator
from bootstrap.web_dialog import automatic, new_task, providers, question
from bootstrap.web_queue_rpc import WebQueueRpc
from contracts import concept_dto as dto
from contracts.web_dto import WebProvider, WebTaskView
from core.tools.id_generator import IdGenerator
from infrastructure.persistence import concept_call_store as calls
from infrastructure.persistence import concept_work_store as concepts
from infrastructure.persistence import web_attempt_store as attempts
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence import web_task_store as store
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.web_check_store import load_checks
from presentation.transport.rpc_router import RpcRouter


@final
class ConceptRpc:
    """Every command answers with the whole state of the tab."""

    def __init__(self, projects: BrowserProjects, settings: SettingsLease) -> None:
        self._projects = projects
        self._settings = settings
        self._coordinator = coordinator(settings)
        self._catalog = self._coordinator.catalog
        self.doc = ConceptDocRpc(self._open, self._state)

    def register(self, router: RpcRouter) -> None:
        router.register("concept.read", dto.ConceptReadParams, self.read)
        self.doc.register(router)
        router.register("concept.configure", dto.ConceptConfigureParams, self.configure)
        router.register("concept.ask", dto.ConceptAskParams, self.ask)
        router.register("concept.decide", dto.ConceptDecideParams, self.decide)

    def attach(self, queue: WebQueueRpc) -> None:
        """Answers of dialogs of concepts are noted, worked on and continued through ``queue``."""
        queue.answered = self.answered
        queue.saved = note_job
        queue.compose = compose
        queue.prepare = self.recover

    async def read(self, principal: Principal, raw: object) -> dto.ConceptState:
        if not isinstance(raw, dto.ConceptReadParams) or (raw.dialog and raw.new_dialog):
            raise invalid("Неверная концепция или беседа.")
        await self.recover(principal)
        return await self._state(principal, raw)

    async def configure(self, principal: Principal, raw: object) -> dto.ConceptState:
        """A withdrawn permission voids prepared questions that carry the text of a file."""
        if not isinstance(raw, dto.ConceptConfigureParams):
            raise invalid("Неверная настройка.")
        place = await self._place(principal, raw.slug, existing=True)
        dialogs = f"{ORIGIN}{raw.slug}"

        def write(connection: sqlite3.Connection) -> int:
            concepts.allow_files(connection, raw.slug, raw.files)
            if raw.files:
                return 0
            tasks = tuple(item.task_id for item in store.session_tasks(connection, dialogs))
            return attempts.requeue(connection, tasks)

        async with self._coordinator.lock():
            if await place.resources.writer.submit(write):
                self._notice(principal)
        return await self._state(principal, dto.ConceptReadParams(slug=raw.slug))

    async def ask(self, principal: Principal, raw: object) -> dto.ConceptState:
        if not isinstance(raw, dto.ConceptAskParams):
            raise invalid("Неверный вопрос.")
        text = question(raw.text)
        place = await self._place(principal, raw.slug, existing=True)
        if raw.dialog:
            task = self._dialog(place, raw.slug, raw.dialog)
        else:
            provider = self._usable(raw.provider_id)
            mode = raw.mode_id or next(iter(provider.modes)).id
            title = place.concept().body.title
            task = new_task(self._catalog, provider.id, mode, "", text, f"{ORIGIN}{raw.slug}")
            task = structs.replace(task, title=f"{title}: {task.title}"[:80], prompt="")
        _ = self._usable(task.provider_id)
        with place.resources.reads.connection() as connection:
            base = concepts.head(connection, principal.project_id, raw.slug)
        new = NewQuestion(
            question_id=IdGenerator.web_task_id(), text=text, prompt="", turn="human",
            state="queued", approval="person", base_revision=base,
            request_owner=f"concept:{principal.project_id}", request_id=raw.request_id[:80],
            request_digest=digest(raw.slug, raw.dialog, raw.provider_id, raw.mode_id, text))
        made = await place.resources.writer.submit(
            lambda connection: questions.create(connection, task, new))
        with place.resources.reads.connection() as connection:
            dialog = questions.task_of(connection, made) or task.task_id
        self._notice(principal)
        return await self._state(principal, dto.ConceptReadParams(slug=raw.slug, dialog=dialog))

    async def decide(self, principal: Principal, raw: object) -> dto.ConceptState:
        if not isinstance(raw, dto.ConceptDecideParams):
            raise invalid("Неверное решение.")
        resources = await self._open(principal)
        with resources.reads.connection() as connection:
            call = calls.find_call(connection, raw.call_id)
            task = store.find_task(connection, call.task_id) if call else None
        if call is None or task is None or not task.origin_session.startswith(ORIGIN):
            raise invalid("Этого изменения уже нет.")
        slug = task.origin_session.removeprefix(ORIGIN)
        _ = await decide(await self._place(principal, slug, existing=True), call, raw.apply)
        if await resources.writer.submit(lambda connection: go_on(connection, task.task_id)):
            self._notice(principal)
        return await self._state(principal, dto.ConceptReadParams(slug=slug, dialog=task.task_id))

    async def answered(self, principal: Principal, task: WebTaskView) -> None:
        """An answer arrived in a dialog of a concept: work on it."""
        if task.origin_session.startswith(ORIGIN):
            await self.recover(principal, task.task_id)

    async def recover(self, principal: Principal, task_id: str = "") -> None:
        """Answers saved but not worked on yet, after a restart too."""
        resources = await self._open(principal)
        if await work(resources, lambda slug: self._place(principal, slug), task_id):
            self._notice(principal)

    def _usable(self, provider_id: str) -> WebProvider:
        provider = self._catalog.providers.get(provider_id)
        if provider is None:
            raise invalid("Выберите сайт.")
        if not automatic(provider, self._coordinator.settings()):
            raise invalid("Модель работает с концепцией только сама. Включите для "
                          + f"{provider.title} «Отправлять и забирать ответ автоматически» "
                          + "в панели Web.")
        return provider

    def _dialog(self, place: ConceptPlace, slug: str, dialog: str) -> WebTaskView:
        with place.resources.reads.connection() as connection:
            task = store.find_task(connection, dialog)
        if task is None or task.origin_session != f"{ORIGIN}{slug}":
            raise invalid("Этот диалог удалён.")
        return task

    def _notice(self, principal: Principal) -> None:
        _ = self._projects.entry(principal).workspace.web_notice()

    async def _open(self, principal: Principal) -> ProjectResources:
        space = self._projects.entry(principal).workspace
        return await space.projects.activate(space.project_id, principal)

    async def _place(self, principal: Principal, slug: str, existing: bool = False,
                     ) -> ConceptPlace:
        entry = self._projects.entry(principal)
        resources = await self._open(principal)
        if existing:
            with resources.reads.connection() as connection:
                if not concepts.head(connection, principal.project_id, slug):
                    raise invalid("Концепция удалена.")
        return ConceptPlace(principal, slug, resources, entry.root,
                            entry.workspace.services.analysis(resources).read)

    async def _state(self, principal: Principal, chosen: dto.ConceptReadParams,
                     ) -> dto.ConceptState:
        resources = await self._open(principal)
        catalog = providers(self._catalog, load_checks(self._settings.connection),
                            self._coordinator.settings())
        return concept_state(resources, principal.project_id, catalog, chosen)
