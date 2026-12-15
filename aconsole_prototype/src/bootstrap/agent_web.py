"""Conversations with web models that the agent of one session starts.

The daemon cannot reach the browser companion itself: it notes the question and
tells the AConsole pages of the project, and an open page hands it to the
companion. Whether an agent may ask at all is decided here, not by the CLI,
because Codex approves every AConsole method by itself.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import final

from msgspec import structs

from bootstrap.approval_card_dto import AgentLaunch
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.browser_errors import invalid
from bootstrap.settings_lease import SettingsLease
from bootstrap.web_dialog import automatic, new_task, next_question, question
from contracts import web_tool_dto as tool
from contracts.web_dto import WebTaskView
from domain.policies.approval_dto import ToolRequest, Verdict
from domain.policies.approval_enums import ActionKind, Effect, RiskLevel
from infrastructure.persistence import web_task_store as store
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.web_settings_store import load_web_settings
from infrastructure.web.web_catalog import WebAccountCatalog

_POLL_S = 1.0
_ALLOWED: set[tuple[str, str]] = set()
"""Sessions whose questions a person has allowed until the daemon stops."""
_REASON = ("The agent asks a web model from your browser account. Allowing lets this session "
           + "ask web models until it ends.")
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
        self._settings = settings
        self._approvals = approvals
        self._notify = notify
        self._catalog = WebAccountCatalog()
        self._waiting: set[asyncio.Task[None]] = set()

    async def call(self, agent: AgentLaunch | None, query: tool.WebToolQuery) -> object:
        if isinstance(query, tool.WebSitesQuery):
            return self._sites()
        if isinstance(query, tool.WebAskQuery):
            return await self._ask(agent, query)
        if isinstance(query, tool.WebDialogsQuery):
            with self._resources.reads.connection() as connection:
                tasks = store.session_tasks(connection, self._key[1])
            return tool.WebDialogs(dialogs=tuple(self._state(task, "") for task in tasks))
        task = self._own(query.dialog)
        if isinstance(query, tool.WebWaitQuery):
            return await self._wait(task, max(1, min(query.seconds, tool.WAIT_LIMIT_S)))
        if isinstance(query, tool.WebReadQuery):
            with self._resources.reads.connection() as connection:
                messages = store.list_messages(connection, task.task_id)
            return tool.WebDialog(state=self._state(task, ""), messages=tuple(
                tool.WebMessage(role=item.role, text=item.text) for item in messages))
        await self._resources.writer.submit(
            lambda connection: store.delete_task(connection, task.task_id))
        return {"deleted": task.task_id}

    def _sites(self) -> tool.WebSites:
        settings = load_web_settings(self._settings.connection)
        return tool.WebSites(sites=tuple(tool.WebSiteInfo(
            site=item.id, title=item.title, modes=tuple(mode.id for mode in item.modes),
            usable=automatic(item, settings)) for item in self._catalog.providers.values()),
            skills=tuple(self._catalog.skills), approval=settings.agents)

    async def _ask(self, agent: AgentLaunch | None, query: tool.WebAskQuery) -> tool.WebDialogState:
        text = question(query.text)
        if query.dialog:
            task = next_question(self._catalog, self._own(query.dialog), text)
        else:
            provider = self._catalog.providers.get(query.site)
            if provider is None:
                raise invalid("Unknown site: read web_sites for the ids.")
            mode = query.mode or (provider.modes[0].id if provider.modes else "")
            task = new_task(self._catalog, provider.id, mode, query.skill, text, self._key[1])
        provider = self._catalog.providers[task.provider_id]
        settings = load_web_settings(self._settings.connection)
        if not automatic(provider, settings):
            raise invalid("The person has not allowed AConsole to send questions to "
                          + f"{provider.title} by itself. Ask them to tick «Отправлять и забирать "
                          + "ответ автоматически» for this site in the Web panel.")
        free = settings.agents == "free" or self._key in _ALLOWED
        if not free and (agent is None or self._approvals is None
                         or not self._approvals.settings.covers(agent.agent)):
            raise invalid("AConsole cannot ask the person here: approvals are off for this "
                          + "agent. The person may choose «без одобрения» in Settings → Web.")
        task = structs.replace(task, hold="" if free else "approval", state="draft")
        await self._resources.writer.submit(lambda connection: store.ask(connection, task, text))
        if free:
            return self._state(task, "", "" if self._notify() else _NO_PAGE)
        if agent is not None:
            waiting = asyncio.create_task(self._approve(agent, task, provider.title, text))
            self._waiting.add(waiting)
            waiting.add_done_callback(self._waiting.discard)
        return self._state(task, "")

    async def _approve(self, agent: AgentLaunch, task: WebTaskView, site: str, text: str) -> None:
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
            _ALLOWED.add(self._key)
        await self._resources.writer.submit(lambda connection: store.hold(
            connection, task.task_id, "" if allowed else "refused"))
        if allowed:
            _ = self._notify()

    async def _wait(self, task: WebTaskView, seconds: int) -> tool.WebDialogState:
        deadline = asyncio.get_running_loop().time() + seconds
        while True:
            found = self._find(task.task_id)
            if found is None:
                raise invalid("The dialog was deleted.")
            answer = self._answer(found)
            state = self._state(found, answer)
            if state.state in ("answered", "refused") \
                    or asyncio.get_running_loop().time() >= deadline:
                return state
            await asyncio.sleep(_POLL_S)

    def _answer(self, task: WebTaskView) -> str:
        if task.state != "imported":
            return ""
        with self._resources.reads.connection() as connection:
            messages = store.list_messages(connection, task.task_id)
        return next((item.text for item in reversed(messages) if item.role == "answer"), "")

    def _state(self, task: WebTaskView, answer: str, note: str = "") -> tool.WebDialogState:
        state = (task.hold or ("waiting_page" if task.state == "draft" else
                               "on_site" if task.state == "sent" else "answered"))
        if state == "waiting_page" and not note:
            note = "The question waits for an AConsole page with the browser extension."
        return tool.WebDialogState(dialog=task.task_id, site=task.provider_id, title=task.title,
                                   state=state, answer=answer, note=note)

    def _find(self, task_id: str) -> WebTaskView | None:
        with self._resources.reads.connection() as connection:
            return store.find_task(connection, task_id)

    def _own(self, task_id: str) -> WebTaskView:
        task = self._find(task_id)
        if task is None or task.origin_session != self._key[1]:
            raise invalid("No such dialog in this session: read web_dialogs.")
        return task
