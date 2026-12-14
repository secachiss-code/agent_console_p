"""Browser commands of the panel for work in browser accounts."""

from __future__ import annotations

from collections.abc import Callable
from time import time_ns
from typing import final

from application.interfaces.outbound.web_browser_protocol import IWebBrowser
from application.use_cases.read_app_snapshot import Principal
from application.use_cases.web_report import on_site, prompt, sources
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_projects import BrowserProjects
from bootstrap.settings_lease import SettingsLease
from contracts import web_dto as dto
from core.tools.id_generator import IdGenerator
from infrastructure.persistence import web_task_store as store
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.web_check_store import load_checks, save_check
from infrastructure.web.web_catalog import WebAccountCatalog
from presentation.transport.rpc_router import RpcRouter

_MAX_TITLE = 200
_MAX_GOAL = 50_000


@final
class WebRpc:
    """Every command answers with the whole state of the panel."""

    def __init__(
        self, projects: BrowserProjects, settings: SettingsLease, browser: IWebBrowser,
        address: Callable[[], str],
    ) -> None:
        self._projects = projects
        self._settings = settings
        self._browser = browser
        self._address = address
        self._catalog = WebAccountCatalog()

    def register(self, router: RpcRouter) -> None:
        router.register("web.list", None, self.list)
        router.register("web.save", dto.WebSaveParams, self.save)
        router.register("web.open", dto.WebOpenParams, self.open)
        router.register("web.import", dto.WebImportParams, self.import_answer)
        router.register("web.verify", dto.WebVerifyParams, self.verify)
        router.register("web.delete", dto.WebTaskParams, self.delete)

    async def list(self, principal: Principal, _raw: object) -> dto.WebState:
        return self._state(await self._open(principal))

    async def save(self, principal: Principal, raw: object) -> dto.WebState:
        if not isinstance(raw, dto.WebSaveParams):
            raise _invalid("Неверные параметры задачи.")
        if self._catalog.mode(raw.provider_id, raw.mode_id) is None:
            raise _invalid("Такого сайта или режима нет в каталоге.")
        skill = self._catalog.skills.get(raw.skill_id)
        if raw.skill_id and skill is None:
            raise _invalid("Такого скилла нет.")
        title, goal = " ".join(raw.title.split()), raw.goal.strip()
        if not goal or len(goal) > _MAX_GOAL or "\0" in goal:
            raise _invalid(f"Опишите задачу: от 1 до {_MAX_GOAL} знаков.")
        if len(title) > _MAX_TITLE or "\0" in title:
            raise _invalid(f"Название длиннее {_MAX_TITLE} знаков.")
        resources = await self._open(principal)
        if raw.task_id is not None:
            _ = _task(resources, raw.task_id)
        task = dto.WebTaskView(
            task_id=raw.task_id or IdGenerator.web_task_id(), provider_id=raw.provider_id,
            mode_id=raw.mode_id, skill_id=raw.skill_id,
            skill_version=skill.version if skill else "",
            title=title or " ".join(goal.split())[:80], goal=goal, prompt=prompt(skill, goal),
            state="draft", session_url="", revision=0, updated_at_ms=0)
        await resources.writer.submit(lambda connection: store.save_task(connection, task))
        return self._state(resources, task.task_id)

    async def open(self, principal: Principal, raw: object) -> dto.WebState:
        if not isinstance(raw, dto.WebOpenParams):
            raise _invalid("Неверный адрес.")
        resources = await self._open(principal)
        if raw.task_id is not None:
            task = _task(resources, raw.task_id)
            provider = self._catalog.providers.get(task.provider_id)
            if provider is None:
                raise _invalid("Этого сайта больше нет в каталоге.")
            # A draft starts a new conversation; later the saved one is shown again.
            saved = task.session_url if task.state != "draft" else ""
            await self._browser.open(saved or provider.url)
            await resources.writer.submit(
                lambda connection: store.mark_sent(connection, task.task_id))
        elif raw.provider_id is not None:
            provider = self._catalog.providers.get(raw.provider_id)
            if provider is None:
                raise _invalid("Такого сайта нет в каталоге.")
            await self._browser.open(provider.url)
        else:
            await self._browser.open(self._address())
        return self._state(resources, raw.task_id)

    async def import_answer(self, principal: Principal, raw: object) -> dto.WebState:
        if not isinstance(raw, dto.WebImportParams):
            raise _invalid("Неверный ответ.")
        text, link = raw.text.strip(), raw.session_url.strip()
        if not text or "\0" in text:
            raise _invalid("Вставьте текст ответа.")
        resources = await self._open(principal)
        task = _task(resources, raw.task_id)
        provider = self._catalog.providers.get(task.provider_id)
        if link and (provider is None or not on_site(link, provider.hosts)):
            raise _invalid("Ссылка на диалог должна вести на сайт этой платформы.")
        found = sources(text, raw.sources)
        _ = await resources.writer.submit(lambda connection: store.import_answer(
            connection, principal.project_id, task, text, found, link))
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
        if not isinstance(raw, dto.WebTaskParams):
            raise _invalid("Неверная задача.")
        resources = await self._open(principal)
        await resources.writer.submit(
            lambda connection: store.delete_task(connection, raw.task_id))
        return self._state(resources)

    async def _open(self, principal: Principal) -> ProjectResources:
        space = self._projects.entry(principal).workspace
        return await space.projects.activate(space.project_id, principal)

    def _state(self, resources: ProjectResources, selected: str | None = None) -> dto.WebState:
        checks = load_checks(self._settings.connection)
        with resources.reads.connection() as connection:
            tasks = store.list_tasks(connection)

        def mode(provider: str, item: dto.WebMode) -> dto.WebModeView:
            check = checks.get((provider, item.id))
            return dto.WebModeView(
                id=item.id, title=item.title, hint=item.hint, documented=item.documented,
                available=check.available if check else None,
                checked_at_ms=check.checked_at_ms if check else None)

        return dto.WebState(
            providers=tuple(dto.WebProviderView(
                id=item.id, title=item.title,
                modes=tuple(mode(item.id, entry) for entry in item.modes))
                for item in self._catalog.providers.values()),
            skills=tuple(dto.WebSkillView(
                id=item.id, title=item.title, description=item.description, version=item.version)
                for item in self._catalog.skills.values()),
            tasks=tasks, obstacle=self._browser.obstacle(), selected=selected)


def _task(resources: ProjectResources, task_id: str) -> dto.WebTaskView:
    with resources.reads.connection() as connection:
        task = store.find_task(connection, task_id)
    if task is None:
        raise _invalid("Эта задача удалена.")
    return task
