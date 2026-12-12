"""Attach the approval service to one CLI launch and release it when the CLI exits."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import msgspec

from bootstrap.approval_card_dto import AgentLaunch
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.opencode_approval_watch import watch_opencode
from infrastructure.agents.approval_hook_launch import (
    agent_kind,
    claude_hooks,
    codex_hook_args,
    hook_environment,
)
from infrastructure.agents.claude_quota_capture import ClaudeQuotaCapture
from infrastructure.agents.codex_hook_trust import ensure_codex_trust
from infrastructure.agents.opencode_private_server import OpenCodeServer
from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.pty.pty_session import PtySession

_servers: dict[str, OpenCodeServer] = {}


async def prepare_launch(
    approvals: BrowserApprovals | None, launch: LocalPtyLaunch | None,
    capture: ClaudeQuotaCapture | None, project_id: str, session_id: str, profile: str,
) -> tuple[LocalPtyLaunch | None, AgentLaunch | None]:
    """Return the launch with hooks and the hook environment, and its approval handle."""
    if launch is None or approvals is None:
        return launch, None
    plain = replace(launch, args=capture.args) if capture else launch
    kind = agent_kind(launch.executable, profile)

    def uncovered(why: str) -> None:
        approvals.cover(project_id, session_id, kind or profile, "unavailable", why)

    if kind is None:
        uncovered(f"AConsole cannot intercept the permission requests of {profile}")
        return plain, None
    if not approvals.url:
        uncovered("The daemon has no address for hooks")
        return plain, None
    agent = approvals.register(project_id, session_id, kind, str(launch.cwd))
    env = hook_environment(approvals.url, agent.token)
    if kind == "claude":
        document = dict(capture.settings) if capture else {}
        document["hooks"] = claude_hooks()
        args: tuple[str, ...] = ("--settings", msgspec.json.encode(document).decode())
    elif kind == "codex":
        args = codex_hook_args()
        if not await ensure_codex_trust(replace(launch, extra_env=env), args):
            uncovered("Codex did not accept the AConsole hooks")
    else:
        server = OpenCodeServer(replace(launch, extra_env=env), strict=approvals.strict)
        if not await server.start():
            approvals.forget(agent)
            uncovered("The OpenCode server of this tab did not start")
            return plain, None
        _servers[agent.token] = server
        args = ("--server", server.url)
        env = (*env, *server.environment())
    return replace(launch, args=args, extra_env=env), agent


def abandon(approvals: BrowserApprovals | None, agent: AgentLaunch | None) -> None:
    if approvals is not None and agent is not None:
        approvals.forget(agent)
        server = _servers.pop(agent.token, None)
        if server is not None:
            _ = asyncio.create_task(server.stop())


def follow_exit(approvals: BrowserApprovals | None, agent: AgentLaunch | None,
                launch: LocalPtyLaunch | None, session: PtySession) -> None:
    """Watch OpenCode requests while the tab runs; forget the launch when it exits."""
    if approvals is None or agent is None or launch is None:
        return
    server = _servers.get(agent.token)

    async def forget() -> None:
        try:
            if server is not None:
                await watch_opencode(approvals, agent, server.client(), session.wait_closed(),
                                     strict=server.strict)
            else:
                _ = await session.wait_closed()
        finally:
            abandon(approvals, agent)

    _ = asyncio.create_task(forget())
