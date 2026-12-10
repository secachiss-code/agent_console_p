"""Answer OpenCode permission requests of one running tab.

OpenCode has no blocking hook: the TUI shows its own dialog while the request
waits in the background service. The watcher polls the service for the tab's
folder, decides each new request once, and replies through the service. A
request that disappears while its card is open was answered in the terminal,
so the card closes without a reply.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable

from bootstrap.approval_card_dto import AgentLaunch
from bootstrap.browser_approvals import BrowserApprovals
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.approval_request_reader import from_opencode
from infrastructure.agents.opencode_permission_client import OpenCodePermissions

_POLL_S = 0.4


async def watch_opencode(service: BrowserApprovals, launch: AgentLaunch,
                         client: OpenCodePermissions, closed: Awaitable[object]) -> None:
    ended = asyncio.ensure_future(closed)
    tasks: dict[str, asyncio.Task[None]] = {}
    try:
        while not ended.done():
            _ = await asyncio.wait({ended}, timeout=_POLL_S)
            if not service.settings.covers("opencode"):
                continue
            pending = await asyncio.to_thread(client.pending, launch.root)
            live = {str(item.get("id")): item for item in pending}
            for request_id, task in tuple(tasks.items()):
                if request_id not in live:
                    _ = task.cancel()
                    del tasks[request_id]
            for request_id, item in live.items():
                if request_id not in tasks:
                    tasks[request_id] = asyncio.create_task(
                        _answer(service, launch, client, item))
    finally:
        for task in tasks.values():
            _ = task.cancel()
        service.forget(launch)


async def _answer(service: BrowserApprovals, launch: AgentLaunch,
                  client: OpenCodePermissions, item: dict[str, JsonValue]) -> None:
    session_id, request_id = item.get("sessionID"), item.get("id")
    if not isinstance(session_id, str) or not isinstance(request_id, str):
        return
    request = from_opencode(item, launch.root)
    decision, reason = await service.decide(launch, request, "permission")
    if decision in ("allow", "deny"):
        reply = "once" if decision == "allow" else "reject"
        _ = await asyncio.to_thread(client.reply, session_id, request_id, reply, reason)
    # "none": leave the request to the dialog in the OpenCode terminal.
