"""Browser commands of the panel for work in browser accounts."""

from __future__ import annotations

from collections.abc import Callable
from time import time_ns
from typing import final

from application.interfaces.outbound.web_browser_protocol import IWebBrowser
from application.use_cases.read_app_snapshot import Principal
from application.use_cases.web_question_dto import NewQuestion, digest
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_projects import BrowserProjects
from bootstrap.settings_lease import SettingsLease
from bootstrap.web_delivery_coordinator import coordinator
from bootstrap.web_dialog import configured, continued, new_task, next_question, providers, question
from bootstrap.web_queue_rpc import Answered, WebQueueRpc
from bootstrap.web_queue_rpc import task_of as _task
from contracts import web_dto as dto
from core.tools.id_generator import IdGenerator
from infrastructure.persistence import web_attempt_store as attempts
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence import web_resolve_store as decisions
from infrastructure.persistence import web_task_store as store
from infrastructure.persistence import web_thread_store as threads
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.web_check_store import load_checks, save_check
from infrastructure.persistence.web_settings_store import load_web_settings, save_web_settings
from infrastructure.web.companion_folder import CompanionFolder
from presentation.transport.rpc_router import RpcRouter


@final
class WebRpc:
    """Every command answers with the whole state of the panel."""

    def __init__(
        self, projects: BrowserProjects, settings: SettingsLease, browser: IWebBrowser,
        address: Callable[[], str], companion: CompanionFolder,
        answered: Answered | None = None,
    ) -> None:
        self._projects = projects
        self._settings = settings
        self._browser = browser
        self._address = address
        self._companion = companion
        self._coordinator = coordinator(settings)
        self._catalog = self._coordinator.catalog
        self.queue = WebQueueRpc(projects, settings, self._state, answered)

    def register(self, router: RpcRouter) -> None:
        router.register("web.list", None, self.list)
        router.register("web.read", dto.WebTaskParams, self.read)
        router.register("web.ask", dto.WebAskParams, self.ask)
        router.register("web.open", dto.WebOpenParams, self.open)
        router.register("web.keep", dto.WebKeepParams, self.keep)
        router.register("web.verify", dto.WebVerifyParams, self.verify)
        router.register("web.delete", dto.WebTaskParams, self.delete)
        router.register("web.configure", dto.WebConfigureParams, self.configure)
        self.queue.register(router)

    async def list(self, principal: Principal, _raw: object) -> dto.WebState:
        resources = await self._open(principal)
        return self._state(resources, None, await self._companion.prepare(self._address()))

    async def read(self, principal: Principal, raw: object) -> dto.WebState:
        if not isinstance(raw, dto.WebTaskParams):
            raise _invalid("Неверный диалог.")
        resources = await self._open(principal)
        return self._state(resources, _task(resources, raw.task_id).task_id)

    async def ask(self, principal: Principal, raw: object) -> dto.WebState:
        """A question of a person joins the queue of its dialog; the page sends it."""
        if not isinstance(raw, dto.WebAskParams):
            raise _invalid("Неверный вопрос.")
        text = question(raw.text)
        resources = await self._open(principal)
        if raw.task_id is not None:
            task = next_question(self._catalog, _task(resources, raw.task_id), text)
        else:
            source = _task(resources, raw.continues).task_id if raw.continues else ""
            task = new_task(self._catalog, raw.provider_id, raw.mode_id, raw.skill_id, text,
                            continues=source)
        with resources.reads.connection() as connection:
            task = continued(self._catalog, connection, task, text)
        new = NewQuestion(
            question_id=IdGenerator.web_task_id(), text=text, prompt=task.prompt, turn="human",
            state="queued", approval="person", request_owner=f"web:{principal.project_id}",
            request_id=raw.request_id[:80], request_digest=digest(
                raw.task_id or "", raw.provider_id, raw.mode_id, raw.skill_id, text, raw.continues))
        made = await resources.writer.submit(
            lambda connection: questions.create(connection, task, new))
        with resources.reads.connection() as connection:
            found = questions.task_of(connection, made) or task.task_id
        self._notice(principal)
        return self._state(resources, found, receipt=made)

    async def open(self, principal: Principal, raw: object) -> dto.WebState:
        """Open a site or AConsole; opening never says that a question was sent."""
        if not isinstance(raw, dto.WebOpenParams):
            raise _invalid("Неверный адрес.")
        resources = await self._open(principal)
        if raw.task_id is not None:
            task = _task(resources, raw.task_id)
            provider = self._catalog.providers.get(task.provider_id)
            if provider is None:
                raise _invalid("Этого сайта больше нет в каталоге.")
            await self._browser.open(task.session_url or provider.url)
        elif raw.provider_id is not None:
            provider = self._catalog.providers.get(raw.provider_id)
            if provider is None:
                raise _invalid("Такого сайта нет в каталоге.")
            await self._browser.open(provider.url)
        else:
            await self._browser.open(self._address())
        return self._state(resources, raw.task_id)

    async def keep(self, principal: Principal, raw: object) -> dto.WebState:
        if not isinstance(raw, dto.WebKeepParams):
            raise _invalid("Неверный ответ.")
        resources = await self._open(principal)
        task = _task(resources, raw.task_id)
        provider = self._catalog.providers.get(task.provider_id)
        title = f"{task.title} · {provider.title if provider else task.provider_id}"
        if not await resources.writer.submit(lambda connection: store.keep_answer(
                connection, principal.project_id, task, title, raw.message_id)):
            raise _invalid("Этого ответа уже нет.")
        return self._state(resources, task.task_id)

    async def verify(self, principal: Principal, raw: object) -> dto.WebState:
        if not isinstance(raw, dto.WebVerifyParams) \
                or self._catalog.mode(raw.provider_id, raw.mode_id) is None:
            raise _invalid("Такого сайта или режима нет в каталоге.")
        resources = await self._open(principal)
        check = None if raw.available is None else dto.WebModeCheck(
            provider_id=raw.provider_id, mode_id=raw.mode_id, available=raw.available,
            checked_at_ms=time_ns() // 1_000_000)
        with self._settings.connection as connection:
            save_check(connection, raw.provider_id, raw.mode_id, check)
        return self._state(resources)

    async def delete(self, principal: Principal, raw: object) -> dto.WebState:
        """A click already granted stays to be reconciled; otherwise the dialog goes."""
        if not isinstance(raw, dto.WebTaskParams):
            raise _invalid("Неверный диалог.")
        resources = await self._open(principal)
        task = _task(resources, raw.task_id)
        if task.head_state in ("submitting", "uncertain"):
            raise _invalid("AConsole не знает, ушёл ли последний вопрос: сначала сверьте его "
                           + "на сайте или закройте беседу.")
        async with self._coordinator.lock():
            await resources.writer.submit(lambda connection: store.delete_task(
                connection, raw.task_id))
        self._notice(principal)
        return self._state(resources)

    async def configure(self, principal: Principal, raw: object) -> dto.WebState:
        """Shared settings change in one order with the grants of clicks."""
        if not isinstance(raw, dto.WebConfigureParams):
            raise _invalid("Неверная настройка.")
        resources = await self._open(principal)
        async with self._coordinator.lock():
            with self._settings.connection as connection:
                before = load_web_settings(connection)
                after = configured(self._catalog, before, raw)
                save_web_settings(connection, after)
            if raw.auto is False:
                _ = await resources.writer.submit(lambda connection: attempts.revoke(
                    connection, store.site_tasks(connection, raw.provider_id), "auto_off"))
            if before.agents == "free" and after.agents != "free":
                _ = await resources.writer.submit(lambda connection: decisions.unapproved(
                    connection, tuple(item.task_id for item in store.list_tasks(connection))))
        self._notice(principal)
        return self._state(resources)

    async def _open(self, principal: Principal) -> ProjectResources:
        space = self._projects.entry(principal).workspace
        return await space.projects.activate(space.project_id, principal)

    def _notice(self, principal: Principal) -> None:
        _ = self._projects.entry(principal).workspace.web_notice()

    def _state(
        self, resources: ProjectResources, selected: str | None = None,
        companion: dto.WebCompanion | None = None, receipt: str = "",
    ) -> dto.WebState:
        settings = load_web_settings(self._settings.connection)
        with resources.reads.connection() as connection:
            tasks = store.list_tasks(connection)
            messages = store.list_messages(connection, selected or "")
            earlier = threads.earlier(connection, selected or "")
            asked = questions.views(connection, selected or "")
        return dto.WebState(
            providers=providers(self._catalog, load_checks(self._settings.connection), settings),
            skills=tuple(dto.WebSkillView(
                id=item.id, title=item.title, description=item.description, version=item.version)
                for item in self._catalog.skills.values()),
            tasks=tasks, obstacle=self._browser.obstacle(), selected=selected,
            messages=messages, earlier=earlier, agents=settings.agents,
            companion=companion, questions=asked, receipt=receipt)
