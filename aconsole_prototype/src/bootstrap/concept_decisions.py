"""A person applies or rejects a change that a web model proposed for a concept.

The check that the proposal still waits and that its base is still the current
revision, the write, and the outcome of the proposal share one writer call. A
plan is validated before anything is written; its graph, receipt and outcome
are one transaction, keyed by the proposal, so a repeat finds the first plan.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Callable

from application.use_cases.concept_tool_text import replace_section
from application.use_cases.draft_graph_dto import DraftEdge, DraftGraph, DraftNode
from application.use_cases.draft_graph_payload import request_digest
from application.use_cases.save_draft_plan_validation import normalize_draft
from application.use_cases.web_delivery_rules import web_conflict
from bootstrap.concept_tools import ConceptPlace, text_arg, texts_arg
from contracts.concept_dto import ConceptCallView
from core.errors.aconsole_error import AconsoleError
from core.tools.json_text_parser import JsonTextParser, JsonValue
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_topology import PlanTopology
from infrastructure.persistence import concept_call_store as calls
from infrastructure.persistence import concept_work_store as concepts
from infrastructure.persistence.concept_revision_ops import load_revision
from infrastructure.persistence.plan_draft_ops import save_draft_if_current
from infrastructure.persistence.plan_writer import save_plan
from infrastructure.persistence.web_sql import now_ms

CHANGED = "Концепция изменилась после этого предложения: запросите его заново."


def check(tool: str, args: dict[str, JsonValue]) -> str:
    """An error in the arguments of a proposed change, shown on its card; empty when fine."""
    try:
        if tool == "plan_draft":
            _ = normalize_draft(graph(args, ""))
        elif not text_arg(args, "markdown").strip():
            return "Пустой текст."
        elif tool == "concept_section" and not text_arg(args, "heading").strip():
            return "Нужен heading."
    except (AconsoleError, ValueError) as error:
        return error.message if isinstance(error, AconsoleError) else str(error)
    return ""


def graph(args: dict[str, JsonValue], title: str) -> DraftGraph:
    raw = args.get("nodes")
    if not isinstance(raw, list) or not raw:
        raise ValueError("Нужен список nodes.")
    nodes: list[DraftNode] = []
    edges: list[DraftEdge] = []
    for step in raw:
        if not isinstance(step, dict):
            raise ValueError("Каждый шаг — объект.")
        key = text_arg(step, "key")
        nodes.append(DraftNode(key=key, level=0, paths=texts_arg(step, "paths"),
                               title=text_arg(step, "title") or key,
                               description=text_arg(step, "description") or None))
        edges.extend(DraftEdge(source_key=before, target_key=key)
                     for before in texts_arg(step, "after"))
    return DraftGraph(nodes=tuple(nodes), edges=tuple(edges), title=text_arg(args, "title")
                      or title)


async def decide(place: ConceptPlace, call: ConceptCallView, apply: bool) -> str:
    """The outcome of the decision; a repeat of the same decision returns it again."""
    wanted = "apply" if apply else "reject"
    if call.decided:
        if call.decided != wanted:
            raise web_conflict(f"По этому предложению уже решено: {call.result}",
                               "decision_conflict", decided=call.decided)
        return call.result
    if call.state != "pending":
        raise web_conflict(f"Это предложение уже закрыто: {call.result}", "decision_closed",
                           state=call.state)
    args = JsonTextParser(call.args).parse()
    values = args if isinstance(args, dict) else {}
    if not apply:
        return await _write(place, call, lambda _: ("rejected", "Человек отклонил это изменение."),
                            wanted)
    if call.tool == "plan_draft":
        try:
            planned = normalize_draft(graph(values, place.concept().body.title))
        except (AconsoleError, ValueError) as error:
            message = error.message if isinstance(error, AconsoleError) else str(error)
            return await _write(place, call, lambda _: ("failed", message), wanted, "")
        return await _write(place, call, lambda connection: _plan(place, call, planned,
                                                                   connection), wanted)
    return await _write(place, call, lambda connection: _text(place, call, values, connection),
                        wanted)


type Change = Callable[[sqlite3.Connection], tuple[str, str]]


async def _write(place: ConceptPlace, call: ConceptCallView, change: Change, wanted: str,
                 decided: str | None = None) -> str:
    def work(connection: sqlite3.Connection) -> str:
        now = calls.find_call(connection, call.call_id)
        if now is None:
            raise web_conflict("Этого предложения уже нет.", "decision_closed")
        if now.state != "pending":
            # Another window decided first: its outcome stands.
            if now.decided and now.decided != wanted:
                raise web_conflict(f"По этому предложению уже решено: {now.result}",
                                   "decision_conflict", decided=now.decided)
            return now.result
        state, result = change(connection)
        mark = decided if decided is not None else (
            "apply" if state == "applied" else "reject" if state == "rejected" else "")
        if not calls.finish(connection, call.call_id, state, result, mark):
            raise web_conflict("Предложение изменилось, пока сохранялось решение.",
                               "decision_closed")
        return result

    return await place.resources.writer.submit(work)


def _text(
    place: ConceptPlace, call: ConceptCallView, args: dict[str, JsonValue],
    connection: sqlite3.Connection,
) -> tuple[str, str]:
    project = place.principal.project_id
    head = concepts.head(connection, project, place.slug)
    if head != call.base_revision:
        return "conflict", CHANGED
    base = load_revision(connection, project, place.slug, head)
    if base is None:
        return "failed", "Концепция удалена."
    markdown = text_arg(args, "markdown")
    if call.tool == "concept_section":
        heading = text_arg(args, "heading").strip()
        markdown = replace_section(base.body.markdown_content, heading, markdown)
        summary = f"Раздел «{heading}»"
    else:
        summary = text_arg(args, "summary") or "Новая версия от модели"
    title = concepts.revision_title(connection, place.slug, head) or base.body.title
    number = concepts.save_concept(connection, project, place.slug, head, title, markdown,
                                   summary, "agent")
    return "applied", f"Сохранена ревизия {number}."


def _plan(
    place: ConceptPlace, call: ConceptCallView, planned: DraftGraph,
    connection: sqlite3.Connection,
) -> tuple[str, str]:
    project = place.principal.project_id
    if concepts.head(connection, project, place.slug) != call.base_revision:
        return "conflict", CHANGED
    key = hashlib.sha256(call.call_id.encode()).hexdigest()[:16]
    plan_id, now = f"plan_{key}", now_ms()
    save_plan(connection, PlanAggregate(
        topology=PlanTopology(plan_id, planned.title or place.slug), nodes=(), edges=(),
        project_id=project, created_at_epoch_ms=now, updated_at_epoch_ms=now))
    receipt = save_draft_if_current(
        connection, project, plan_id, 0, planned.nodes, planned.edges,
        request_id=f"concept-{key}", request_digest=request_digest(0, planned),
        actor_id="human")
    return "applied", (f"Черновик плана {receipt.plan_id}: шагов {len(planned.nodes)}, "
                       + f"связей {len(planned.edges)}. Человек утверждает его во вкладке Plan.")
