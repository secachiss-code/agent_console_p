"""Browser commands of the Concepts tab: the document and the work of a web model on it."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from typing import final

from msgspec import structs

from application.use_cases.concept_source import ConceptSource, SourceLike
from application.use_cases.concept_tool_text import first_question
from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_errors import invalid
from bootstrap.browser_projects import BrowserProjects
from bootstrap.concept_tools import ConceptPlace
from bootstrap.concept_work import ORIGIN, ConceptWork
from bootstrap.settings_lease import SettingsLease
from bootstrap.web_dialog import automatic, new_task, providers, question
from contracts import concept_dto as dto
from contracts.web_dto import WebSource, WebTaskView
from infrastructure.persistence import concept_work_store as concepts
from infrastructure.persistence import web_task_store as store
from infrastructure.persistence.web_check_store import load_checks
from infrastructure.persistence.web_settings_store import load_web_settings
from infrastructure.web.web_catalog import WebAccountCatalog
from presentation.transport.rpc_router import RpcRouter

_MAX_TEXT = 200_000


@final
class ConceptRpc:
    """Every command answers with the whole state of the tab."""

    def __init__(self, projects: BrowserProjects, settings: SettingsLease) -> None:
        self._projects = projects
        self._settings = settings
        self._catalog = WebAccountCatalog()

    def register(self, router: RpcRouter) -> None:
        router.register("concept.read", dto.ConceptReadParams, self.read)
        router.register("concept.save", dto.ConceptSaveParams, self.save)
        router.register("concept.delete", dto.ConceptRefParams, self.delete)
        router.register("concept.configure", dto.ConceptConfigureParams, self.configure)
        router.register("concept.ask", dto.ConceptAskParams, self.ask)
        router.register("concept.decide", dto.ConceptDecideParams, self.decide)

    async def read(self, principal: Principal, raw: object) -> dto.ConceptState:
        if not isinstance(raw, dto.ConceptReadParams):
            raise invalid("Неверная концепция.")
        return await self._state(principal, raw.slug, raw.revision, raw.dialog)

    async def save(self, principal: Principal, raw: object) -> dto.ConceptState:
        if not isinstance(raw, dto.ConceptSaveParams):
            raise invalid("Неверная концепция.")
        title, text = " ".join(raw.title.split())[:200], raw.markdown.strip()
        if not title or not text or len(text) > _MAX_TEXT or "\0" in text:
            raise invalid("Нужны название и текст концепции до 200 000 знаков.")
        slug = raw.slug or f"concept_{secrets.token_hex(8)}"
        place = await self._place(principal, slug)
        _ = await place.resources.writer.submit(lambda connection: concepts.save_concept(
            connection, principal.project_id, slug, raw.revision if raw.slug else 0, title,
            text, "Правка человека" if raw.slug else "Начало", "human"))
        return await self._state(principal, slug)

    async def delete(self, principal: Principal, raw: object) -> dto.ConceptState:
        if not isinstance(raw, dto.ConceptRefParams):
            raise invalid("Неверная концепция.")
        place = await self._place(principal, raw.slug)
        await place.resources.writer.submit(
            lambda connection: concepts.delete_concept(connection, principal.project_id, raw.slug))
        return await self._state(principal, "")

    async def configure(self, principal: Principal, raw: object) -> dto.ConceptState:
        if not isinstance(raw, dto.ConceptConfigureParams):
            raise invalid("Неверная настройка.")
        place = await self._place(principal, raw.slug, existing=True)
        await place.resources.writer.submit(
            lambda connection: concepts.allow_files(connection, raw.slug, raw.files))
        return await self._state(principal, raw.slug)

    async def ask(self, principal: Principal, raw: object) -> dto.ConceptState:
        if not isinstance(raw, dto.ConceptAskParams):
            raise invalid("Неверный вопрос.")
        text = question(raw.text)
        place = await self._place(principal, raw.slug, existing=True)
        work = ConceptWork(place, self._notice(principal))
        if raw.dialog:
            task = self._dialog(place, raw.slug, raw.dialog)
            self._usable(task.provider_id)
            _ = await work.report(task.task_id, text)
            return await self._state(principal, raw.slug, dialog=task.task_id)
        self._usable(raw.provider_id)
        mode = raw.mode_id or next(iter(self._catalog.providers[raw.provider_id].modes)).id
        with place.resources.reads.connection() as connection:
            saved = concepts.read_concept(connection, principal.project_id, raw.slug)
            files = concepts.files_allowed(connection, raw.slug)
        if saved is None:
            raise invalid("Концепция удалена.")
        task = new_task(self._catalog, raw.provider_id, mode, "", text, f"{ORIGIN}{raw.slug}")
        task = structs.replace(task, title=f"{saved.body.title}: {task.title}"[:80],
                               prompt=first_question(saved.body.title,
                                                     saved.body.markdown_content, files, text))
        await place.resources.writer.submit(lambda connection: store.ask(connection, task, text))
        _ = self._notice(principal)()
        return await self._state(principal, raw.slug, dialog=task.task_id)

    async def decide(self, principal: Principal, raw: object) -> dto.ConceptState:
        if not isinstance(raw, dto.ConceptDecideParams):
            raise invalid("Неверное решение.")
        space = self._projects.entry(principal).workspace
        resources = await space.projects.activate(space.project_id, principal)
        with resources.reads.connection() as connection:
            call = concepts.find_call(connection, raw.call_id)
            task = store.find_task(connection, call.task_id) if call else None
        if call is None or task is None or call.state != "pending":
            raise invalid("Это изменение уже решено или удалено.")
        slug = task.origin_session.removeprefix(ORIGIN)
        place = await self._place(principal, slug, existing=True)
        await ConceptWork(place, self._notice(principal)).decide(call, raw.apply)
        return await self._state(principal, slug, dialog=task.task_id)

    async def answered(self, principal: Principal, task: WebTaskView) -> None:
        """An answer arrived in a dialog of a concept: run its tools."""
        if not task.origin_session.startswith(ORIGIN):
            return
        place = await self._place(principal, task.origin_session.removeprefix(ORIGIN))
        await ConceptWork(place, self._notice(principal)).answered(task)

    def _usable(self, provider_id: str) -> None:
        provider = self._catalog.providers.get(provider_id)
        if provider is None:
            raise invalid("Выберите сайт.")
        if not automatic(provider, load_web_settings(self._settings.connection)):
            raise invalid("Модель работает с концепцией только сама. Включите для "
                          + f"{provider.title} «Отправлять и забирать ответ автоматически» "
                          + "в панели Web.")

    def _dialog(self, place: ConceptPlace, slug: str, dialog: str) -> WebTaskView:
        with place.resources.reads.connection() as connection:
            task = store.find_task(connection, dialog)
        if task is None or task.origin_session != f"{ORIGIN}{slug}":
            raise invalid("Этот диалог удалён.")
        return task

    def _notice(self, principal: Principal) -> Callable[[], int]:
        return self._projects.entry(principal).workspace.web_notice

    async def _place(self, principal: Principal, slug: str, existing: bool = False,
                     ) -> ConceptPlace:
        entry = self._projects.entry(principal)
        space = entry.workspace
        resources = await space.projects.activate(space.project_id, principal)
        if existing:
            with resources.reads.connection() as connection:
                if concepts.read_concept(connection, principal.project_id, slug) is None:
                    raise invalid("Концепция удалена.")
        return ConceptPlace(principal, slug, resources, entry.root,
                            space.services.analysis(resources).read)

    async def _state(self, principal: Principal, slug: str, revision: int = 0,
                     dialog: str = "") -> dto.ConceptState:
        space = self._projects.entry(principal).workspace
        resources = await space.projects.activate(space.project_id, principal)
        project = principal.project_id
        catalog = providers(self._catalog, load_checks(self._settings.connection),
                            load_web_settings(self._settings.connection))
        with resources.reads.connection() as connection:
            items = concepts.list_concepts(connection, project)
            chosen = slug or (items[0].slug if items else "")
            saved = concepts.read_concept(connection, project, chosen, revision) if chosen else None
            if saved is None:
                return dto.ConceptState(concepts=items, providers=catalog)
            dialogs = store.session_tasks(connection, f"{ORIGIN}{chosen}")
            shown = dialog if any(item.task_id == dialog for item in dialogs) else (
                dialogs[0].task_id if dialogs else None)
            current = next(item.revision for item in items if item.slug == chosen)
            return dto.ConceptState(
                concepts=items, providers=catalog, selected=chosen, title=saved.body.title,
                markdown=saved.body.markdown_content, revision=saved.revision_num,
                current=current, files=concepts.files_allowed(connection, chosen),
                sources=_sources(saved.body.sources),
                dialogs=dialogs, dialog=shown,
                messages=store.list_messages(connection, shown) if shown else (),
                calls=concepts.task_calls(connection, shown) if shown else ())


def _sources(found: tuple[SourceLike, ...]) -> tuple[WebSource, ...]:
    """Saved sources come as records or plain addresses, by the age of the revision."""
    shown: list[WebSource] = []
    for item in found:
        if isinstance(item, ConceptSource):
            shown.append(WebSource(url=item.url, title=item.title))
        elif isinstance(item, str):
            shown.append(WebSource(url=item))
        else:
            shown.append(WebSource(url=item.get("url", ""), title=item.get("title", "")))
    return tuple(source for source in shown if source.url)
