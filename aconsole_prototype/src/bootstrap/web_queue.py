"""Claim, delivery and decisions of questions, shared by the Web panel and the Concepts tab.

Every check that guards a write runs in the same writer call as the write.
The lock of the coordinator orders them against changes of the shared settings.
"""

from __future__ import annotations

import asyncio
import sqlite3

from application.use_cases.web_delivery_rules import SEND_WINDOW_MS
from application.use_cases.web_question_dto import WebQuestion
from bootstrap.web_compose import Compose, ours
from bootstrap.web_delivery_coordinator import WebCoordinator
from bootstrap.web_dialog import job
from contracts import web_dto as dto
from contracts import web_queue_dto as queue_dto
from infrastructure.persistence import web_attempt_store as attempts
from infrastructure.persistence import web_file_store as files
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence import web_resolve_store as decisions
from infrastructure.persistence import web_task_store as store
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.web_settings_store import WebSettings


async def claim(
    resources: ProjectResources, coordinator: WebCoordinator, instance: str,
    compose: Compose | None = None, own: Compose | None = None,
) -> queue_dto.WebJob | None:
    """At most one question for one attempt; ``None`` when there is no work.

    ``compose`` makes the text of dialogs of concepts, ``own`` of dialogs of a person."""
    async with coordinator.lock():
        settings = coordinator.settings()
        auto, live = coordinator.auto_sites(settings), coordinator.live_runs()

        def work(connection: sqlite3.Connection) -> queue_dto.WebJob | None:
            _ = attempts.release_expired(connection)
            for head in attempts.queued_heads(connection):
                task = store.find_task(connection, head.task_id)
                if task is None or task.provider_id not in coordinator.catalog.providers:
                    continue
                if _withheld(connection, task, head, settings, auto, live):
                    continue
                maker = compose if task.origin_session.startswith("concept:") else (
                    own if ours(task) else None)
                prompt, reason = maker(connection, task, head) if maker else (head.prompt, "")
                if reason == "wait":
                    continue
                if reason:
                    _ = questions.move(connection, head, "hold", reason)
                    continue
                attempt = attempts.start(connection, head, instance, prompt)
                if attempt is not None:
                    return job(coordinator.catalog, task, head, attempt, prompt,
                               task.provider_id in auto,
                               files.attached(connection, task.task_id, head.question_id))
            return None

        return await resources.writer.submit(work)


def _withheld(
    connection: sqlite3.Connection, task: dto.WebTaskView, head: WebQuestion,
    settings: WebSettings, auto: frozenset[str], live: frozenset[str],
) -> bool:
    """Questions of agents and of web models go out only while they are still allowed."""
    if head.turn == "human" and not task.origin_session.startswith("concept:"):
        return False
    if task.provider_id not in auto:
        return questions.move(connection, head, "hold", "auto_off") is not None or True
    reason = agent_block(task, head, settings, live)
    if reason:
        _ = decisions.to_approval(connection, head, reason)
    return reason != ""


def agent_block(
    task: dto.WebTaskView, question: WebQuestion, settings: WebSettings, live: frozenset[str],
) -> str:
    """Why a question of an agent may not go now, or an empty text."""
    if question.turn != "agent" or settings.agents == "free" or question.approval == "person":
        return ""
    if question.approval == "free":
        return "policy_changed"
    if question.approval == "run" and task.run_owner in live:
        return ""
    return "run_ended"


async def deliver(
    resources: ProjectResources, coordinator: WebCoordinator, event: queue_dto.WebDeliveryParams,
) -> queue_dto.WebDelivery:
    if event.event == "begin_send":
        return await _begin_send(resources, coordinator, event)
    ids = (event.task_id, event.question_id, event.attempt_id)
    if event.event == "renew":
        state = await resources.writer.submit(lambda connection: attempts.renew(connection, *ids))
    elif event.event in ("needs_user", "sent", "uncertain"):
        state = await resources.writer.submit(lambda connection: attempts.report(
            connection, *ids, event.event, event.reason[:80]))
    else:
        state = "stale"
    return queue_dto.WebDelivery(state=state, reason="stale_attempt" if state == "stale" else "")


async def _begin_send(
    resources: ProjectResources, coordinator: WebCoordinator, event: queue_dto.WebDeliveryParams,
) -> queue_dto.WebDelivery:
    ids = (event.task_id, event.question_id, event.attempt_id)
    async with coordinator.lock():
        settings = coordinator.settings()
        auto, live = coordinator.auto_sites(settings), coordinator.live_runs()

        def work(connection: sqlite3.Connection) -> attempts.Grant:
            task = store.find_task(connection, event.task_id)
            held = attempts.current(connection, *ids)
            if task is not None and held is not None and not held[0].granted:
                if task.provider_id not in auto:
                    _ = questions.move(connection, held[0], "revoke", "auto_off")
                    return attempts.Grant("needs_user", False, "auto_off")
                blocked = agent_block(task, held[0], settings, live)
                if blocked and decisions.to_approval(connection, held[0], blocked):
                    return attempts.Grant("approval", False, blocked)
            return attempts.begin_send(connection, *ids)

        # The write is finished even when the page that asked goes away meanwhile.
        grant = await asyncio.shield(resources.writer.submit(work))
    return queue_dto.WebDelivery(state=grant.state, granted=grant.granted,
                           window_ms=SEND_WINDOW_MS if grant.granted else 0, reason=grant.reason)


async def resolve(
    resources: ProjectResources, coordinator: WebCoordinator, params: queue_dto.WebResolveParams,
) -> str:
    async with coordinator.lock():
        return await resources.writer.submit(lambda connection: decisions.resolve(
            connection, params.task_id, params.question_id, params.action))


async def recover(resources: ProjectResources) -> int:
    """Leases and clicks whose time ran out, also when a notice was lost."""
    return await resources.writer.submit(attempts.release_expired)
