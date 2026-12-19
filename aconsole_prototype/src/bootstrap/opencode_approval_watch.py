"""Answer OpenCode permission requests of one running tab.

OpenCode has no blocking hook: the TUI shows its own dialog while the request
waits in the tab's server. The watcher polls that server for the tab's folder
and puts each new request before the approval service. A request is over when
the server confirmed our reply, or when a list that was read successfully no
longer has it (it was answered in the terminal). A failed read says nothing
about the requests, so their cards stay.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable

from bootstrap.approval_card_dto import AgentLaunch
from bootstrap.browser_approvals import BrowserApprovals
from core.tools.json_text_parser import JsonValue
from domain.policies.approval_dto import Verdict
from domain.policies.approval_enums import Effect
from infrastructure.agents.approval_request_reader import from_opencode
from infrastructure.agents.opencode_permission_client import OpenCodePermissions

_POLL_S = 0.4
_RETRY_S = 0.5


async def watch_opencode(service: BrowserApprovals, launch: AgentLaunch,
                         client: OpenCodePermissions, closed: Awaitable[object],
                         *, strict: bool = False, unified: bool = False) -> None:
    """``strict``: the server was started so that every tool asks."""
    ended = asyncio.ensure_future(closed)
    tasks: dict[str, asyncio.Task[None]] = {}
    try:
        while not ended.done():
            _ = await asyncio.wait({ended}, timeout=_POLL_S)
            if not service.settings.covers("opencode") and not unified:
                _cancel(tasks)
                continue
            pending = await asyncio.to_thread(client.pending, launch.root)
            if pending is None:
                _cover(service, launch, "lost", "No connection to the OpenCode server")
                continue
            if service.strict and not strict:
                _cover(service, launch, "partial",
                       "Restart the agent: it was started before this mode was chosen")
            else:
                _cover(service, launch, "active")
            live = {str(item.get("id")): item for item in pending}
            _cancel(tasks, keep=live)
            for request_id, item in live.items():
                if request_id not in tasks:
                    tasks[request_id] = asyncio.create_task(
                        _answer(service, launch, client, item, unified=unified))
    finally:
        _cancel(tasks)
        service.forget(launch)


async def _answer(service: BrowserApprovals, launch: AgentLaunch,
                  client: OpenCodePermissions, item: dict[str, JsonValue],
                  *, unified: bool = False) -> None:
    session_id, request_id = item.get("sessionID"), item.get("id")
    if not isinstance(session_id, str) or not isinstance(request_id, str):
        return
    delivered = False

    async def send(decision: str, reason: str = "") -> bool:
        nonlocal delivered
        reply = "once" if decision == "allow" else "reject"
        delivered = await asyncio.to_thread(client.reply, session_id, request_id, reply, reason)
        return delivered

    request = from_opencode(item, launch.root)
    decision, reason = await service.decide(launch, request, "permission", send)
    if unified and decision == "none":
        decision, reason = await service.queue.ask(
            launch, request, Verdict(Effect.ASK, "OpenCode permission request"), "permission",
            native=False, timeout_s=max(10, min(service.settings.timeout_s, 840)),
            on_timeout="deny", deliver=send)
    # "none": leave the request to the dialog in the OpenCode terminal. Otherwise
    # repeat until confirmed; the watcher cancels this task once the request is gone.
    while decision in ("allow", "deny") and not delivered:
        if not await send(decision, reason):
            await asyncio.sleep(_RETRY_S)


def _cancel(tasks: dict[str, asyncio.Task[None]], keep: dict[str, dict[str, JsonValue]]
            | None = None) -> None:
    for request_id, task in tuple(tasks.items()):
        if keep is None or request_id not in keep:
            _ = task.cancel()
            del tasks[request_id]


def _cover(service: BrowserApprovals, launch: AgentLaunch, state: str, detail: str = "") -> None:
    service.cover(launch.project_id, launch.session_id, launch.agent, state, detail)
