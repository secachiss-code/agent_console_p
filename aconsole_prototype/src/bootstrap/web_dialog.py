"""Rules of a conversation with a site shared by the panel and by agents."""

from __future__ import annotations

import sqlite3

from msgspec import structs

from application.use_cases.web_delivery_rules import LEASE_MS
from application.use_cases.web_handoff import Turn, handoff
from application.use_cases.web_question_dto import WebQuestion
from application.use_cases.web_report import prompt
from bootstrap.browser_errors import invalid
from contracts import web_dto as dto
from contracts import web_queue_dto as queue_dto
from core.tools.id_generator import IdGenerator
from infrastructure.persistence.web_settings_store import AGENT_POLICIES, WebSettings
from infrastructure.persistence.web_thread_store import thread
from infrastructure.web.web_catalog import WebAccountCatalog

MAX_QUESTION = 50_000


def question(text: str) -> str:
    text = text.strip()
    if not text or len(text) > MAX_QUESTION or "\0" in text:
        raise invalid(f"Напишите вопрос: от 1 до {MAX_QUESTION} знаков.")
    return text


def new_task(
    catalog: WebAccountCatalog, provider_id: str, mode_id: str, skill_id: str, text: str,
    origin: str = "", run_owner: str = "", continues: str = "", session: str = "",
) -> dto.WebTaskView:
    if catalog.mode(provider_id, mode_id) is None:
        raise invalid("Такого сайта или режима нет в каталоге.")
    skill = catalog.skills.get(skill_id)
    if skill_id and skill is None:
        raise invalid("Такого скилла нет.")
    return dto.WebTaskView(
        task_id=IdGenerator.web_task_id(), provider_id=provider_id, mode_id=mode_id,
        skill_id=skill_id, skill_version=skill.version if skill else "",
        title=" ".join(text.split())[:80], prompt=prompt(skill, text), state="draft",
        session_url="", updated_at_ms=0, origin_session=origin, run_owner=run_owner,
        continues=continues, session_id=session)


def next_question(
    catalog: WebAccountCatalog, found: dto.WebTaskView, text: str,
) -> dto.WebTaskView:
    # Until the site knows the skill, it goes with every version of the question.
    skill = catalog.skills.get(found.skill_id) if found.session_url == "" else None
    return structs.replace(found, prompt=prompt(skill, text))


def continued(
    catalog: WebAccountCatalog, connection: sqlite3.Connection, task: dto.WebTaskView, text: str,
) -> dto.WebTaskView:
    """``task`` with what was said on other sites, until its own site has the conversation."""
    if not task.continues or task.session_url:
        return task

    def title(ident: str) -> str:
        found = catalog.providers.get(ident)
        return found.title if found else ident

    past = [Turn(item.role, item.question_id, title(item.provider_id), item.text)
            for item in thread(connection, task.continues)]
    return next_question(catalog, task, handoff(past, text))


def automatic(provider: dto.WebProvider, settings: WebSettings) -> bool:
    """A site whose terms speak against automation waits for a person to allow it."""
    return settings.auto.get(provider.id, provider.terms == "")


def providers(
    catalog: WebAccountCatalog, checks: dict[tuple[str, str], dto.WebModeCheck],
    settings: WebSettings,
) -> tuple[dto.WebProviderView, ...]:
    def mode(provider: str, item: dto.WebMode) -> dto.WebModeView:
        check = checks.get((provider, item.id))
        return dto.WebModeView(
            id=item.id, title=item.title, hint=item.hint, documented=item.documented,
            available=check.available if check else None,
            checked_at_ms=check.checked_at_ms if check else None)

    return tuple(dto.WebProviderView(
        id=item.id, title=item.title, url=item.url, terms=item.terms,
        auto=automatic(item, settings), modes=tuple(mode(item.id, entry) for entry in item.modes))
        for item in catalog.providers.values())


def job(
    catalog: WebAccountCatalog, task: dto.WebTaskView, question: WebQuestion, attempt: str,
    prompt: str, auto: bool,
) -> queue_dto.WebJob | None:
    """A claimed question for the companion; it sends only on a site allowed to."""
    provider = catalog.providers.get(task.provider_id)
    if provider is None:
        return None
    mode = next((item.title for item in provider.modes if item.id == task.mode_id), task.mode_id)
    first_mode = bool(provider.modes) and task.mode_id == provider.modes[0].id
    return queue_dto.WebJob(
        task_id=task.task_id, question_id=question.question_id, attempt_id=attempt,
        provider_id=provider.id, url=task.session_url or provider.url,
        resumed=task.session_url != "", mode=mode, prompt=prompt,
        send=auto and (task.session_url != "" or first_mode), lease_ms=LEASE_MS)


def configured(
    catalog: WebAccountCatalog, current: WebSettings, change: dto.WebConfigureParams,
) -> WebSettings:
    if change.agents:
        if change.agents not in AGENT_POLICIES:
            raise invalid("Нет такого порядка для агентов.")
        current = structs.replace(current, agents=change.agents)
    if change.auto is not None:
        if change.provider_id not in catalog.providers:
            raise invalid("Такого сайта нет в каталоге.")
        current = structs.replace(current, auto={**current.auto, change.provider_id: change.auto})
    return current
