"""Conversations with web models that the agent of one session starts.

The daemon cannot reach the browser companion itself: it queues the question and
tells the AConsole pages of the project, and an open page with the extension
claims it. Whether an agent may ask at all is decided here, not by the CLI,
because Codex approves every AConsole method by itself. An approval lasts as
long as the CLI run that got it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import final

from msgspec import structs

from application.use_cases.web_question_dto import NewQuestion, digest
from bootstrap.agent_web_state import dialog_state, wait
from bootstrap.approval_card_dto import AgentLaunch
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.browser_errors import invalid
from bootstrap.settings_lease import SettingsLease
from bootstrap.web_delivery_coordinator import coordinator, run_digest
from bootstrap.web_dialog import automatic, new_task, next_question, question
from contracts import web_tool_dto as tool
from contracts.web_dto import WebTaskView
from core.tools.id_generator import IdGenerator
from domain.policies.approval_dto import ToolRequest, Verdict
from domain.policies.approval_enums import ActionKind, Effect, RiskLevel
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence import web_resolve_store as decisions
from infrastructure.persistence import web_task_store as store
from infrastructure.persistence.project_db_registry import ProjectResources

_ALLOWED: set[str] = set()
"""CLI runs whose questions a person has allowed; checked against the runs still alive."""
_REASON = ("The agent asks a web model from your browser account. Allowing lets this run of "
           + "the agent ask web models until it ends.")
_NO_PAGE = ("No AConsole page with the browser extension is open: the question goes out "
            + "when the person opens one.")


@final
class AgentWeb:
    def __init__(
        self, project_id: str, session_id: str, resources: ProjectResources,
        settings: SettingsLease, approvals: BrowserApprovals | None, notify: Callable[[], int],
    ) -> None:
        self._key = (project_id, session_id)
        self._resources = resources
        self._approvals = approvals
        self._notify = notify
        self._coordinator = coordinator(settings)
        if approvals is not None:
            self._coordinator.approvals = approvals
        self._catalog = self._coordinator.catalog
        self._waiting: set[asyncio.Task[None]] = set()

    async def call(self, agent: AgentLaunch | None, query: tool.WebToolQuery) -> object:
        if isinstance(query, tool.WebSitesQuery):
            return self._sites()
        if isinstance(query, tool.WebAskQuery):
            return await self._ask(agent, query)
        if isinstance(query, tool.WebDialogsQuery):
            with self._resources.reads.connection() as connection:
                tasks = store.session_tasks(connection, self._key[1])
            return tool.WebDialogs(dialogs=tuple(
                dialog_state(self._resources, task) for task in tasks))
        task = self._own(query.dialog)
        if isinstance(query, tool.WebWaitQuery):
            return await wait(self._resources, task, query.question,
                              max(1, min(query.seconds, tool.WAIT_LIMIT_S)))
        if isinstance(query, tool.WebReadQuery):
            with self._resources.reads.connection() as connection:
                messages = store.list_messages(connection, task.task_id)
            return tool.WebDialog(state=dialog_state(self._resources, task), messages=tuple(
                tool.WebMessage(role=item.role, text=item.text) for item in messages))
        if task.head_state in ("submitting", "uncertain"):
            raise invalid("AConsole does not know yet whether the last question reached the "
                          + "site; the person reconciles it in the Web panel first.")
        await self._resources.writer.submit(
            lambda connection: store.delete_task(connection, task.task_id))
        return {"deleted": task.task_id}

    def _sites(self) -> tool.WebSites:
        settings = self._coordinator.settings()
        return tool.WebSites(sites=tuple(tool.WebSiteInfo(
            site=item.id, title=item.title, modes=tuple(mode.id for mode in item.modes),
            usable=automatic(item, settings)) for item in self._catalog.providers.values()),
            skills=tuple(self._catalog.skills), approval=settings.agents)

    async def _ask(self, agent: AgentLaunch | None, query: tool.WebAskQuery) -> tool.WebDialogState:
        text = question(query.text)
        run = run_digest(agent.token) if agent is not None else ""
        if query.dialog:
            task = structs.replace(next_question(self._catalog, self._own(query.dialog), text),
                                   run_owner=run)
        else:
            provider = self._catalog.providers.get(query.site)
            if provider is None:
                raise invalid("Unknown site: read web_sites for the ids.")
            mode = query.mode or (provider.modes[0].id if provider.modes else "")
            task = new_task(self._catalog, provider.id, mode, query.skill, text, self._key[1],
                            run, session=self._key[1])
        provider = self._catalog.providers[task.provider_id]
        settings = self._coordinator.settings()
        if not automatic(provider, settings):
            raise invalid("The person has not allowed AConsole to send questions to "
                          + f"{provider.title} by itself. Ask them to tick «Отправлять и забирать "
                          + "ответ автоматически» for this site in the Web panel.")
        approval = ("free" if settings.agents == "free" else
                    "run" if run and run in _ALLOWED and run in self._coordinator.live_runs()
                    else "")
        if not approval and (agent is None or self._approvals is None
                             or not self._approvals.settings.covers(agent.agent)):
            raise invalid("AConsole cannot ask the person here: approvals are off for this "
                          + "agent. The person may choose «без одобрения» in Settings → Web.")
        new = NewQuestion(
            question_id=IdGenerator.web_task_id(), text=text, prompt=task.prompt, turn="agent",
            state="queued" if approval else "approval", reason=approval, approval=approval,
            request_owner=f"agent:{self._key[0]}:{self._key[1]}", request_id=query.request_id[:80],
            request_digest=digest(query.dialog, query.site, query.mode, query.skill, text))
        made = await self._resources.writer.submit(
            lambda connection: questions.create(connection, task, new))
        with self._resources.reads.connection() as connection:
            task = store.find_task(connection, questions.task_of(connection, made)
                                   or task.task_id) or task
        if approval:
            return dialog_state(self._resources, task, made, "" if self._notify() else _NO_PAGE)
        if agent is not None and made == new.question_id:
            waiting = asyncio.create_task(self._approve(agent, task, provider.title, text, made))
            self._waiting.add(waiting)
            waiting.add_done_callback(self._waiting.discard)
        return dialog_state(self._resources, task, made)

    async def _approve(
        self, agent: AgentLaunch, task: WebTaskView, site: str, text: str, made: str,
    ) -> None:
        approvals = self._approvals
        if approvals is None:
            return
        request = ToolRequest(agent.agent, "web_ask", ActionKind.WEB,
                              detail=f"{site}: {' '.join(text.split())[:280]}", cwd=agent.root)
        decision, _ = await approvals.queue.ask(
            agent, request, Verdict(Effect.ASK, _REASON, "web", RiskLevel.HIGH), "pre",
            native=False, timeout_s=max(10, min(approvals.settings.timeout_s, 840)),
            on_timeout="deny", deliver=None)
        allowed = decision == "allow"
        if allowed:
            _ALLOWED.add(run_digest(agent.token))
        # Only this question, and only while it still waits for this decision.
        moved = await self._resources.writer.submit(lambda connection: decisions.approve(
            connection, task.task_id, made, allowed))
        if moved:
            _ = self._notify()

    def _own(self, task_id: str) -> WebTaskView:
        with self._resources.reads.connection() as connection:
            task = store.find_task(connection, task_id)
        if task is None or task.origin_session != self._key[1]:
            raise invalid("No such dialog in this session: read web_dialogs.")
        return task
