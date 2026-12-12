"""Attach approvals and usage tracking to one CLI launch, and release them at its exit."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import msgspec

from bootstrap.approval_card_dto import AgentLaunch
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.opencode_approval_watch import watch_opencode
from bootstrap.usage_tracker import UsageTracker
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
    usage: UsageTracker,
) -> tuple[LocalPtyLaunch | None, AgentLaunch | None]:
    """Return the launch with hooks and the hook environment, and its approval handle."""
    if launch is None:
        await usage.unlinked(profile, "The agent runs isolated from AConsole hooks")
        return None, None
    plain = replace(launch, args=capture.args) if capture else launch
    kind = agent_kind(launch.executable, profile)

    async def unlinked(why: str) -> None:
        if capture is None:
            await usage.unlinked(kind or profile, why)

    if approvals is None:
        await unlinked("The agent was started without AConsole hooks")
        return plain, None

    def uncovered(why: str) -> None:
        approvals.cover(project_id, session_id, kind or profile, "unavailable", why)

    if kind is None:
        uncovered(f"AConsole cannot intercept the permission requests of {profile}")
        await unlinked(f"AConsole cannot read the token usage of {profile}")
        return plain, None
    if not approvals.url:
        uncovered("The daemon has no address for hooks")
        await unlinked("The daemon has no address for hooks")
        return plain, None
    started = usage.codex_started if kind == "codex" else None
    agent = approvals.register(project_id, session_id, kind, str(launch.cwd), started)
    env = hook_environment(approvals.url, agent.token)
    if kind == "claude":
        document = dict(capture.settings) if capture else {}
        document["hooks"] = claude_hooks()
        args: tuple[str, ...] = ("--settings", msgspec.json.encode(document).decode())
    elif kind == "codex":
        args = codex_hook_args()
        if not await ensure_codex_trust(replace(launch, extra_env=env), args):
            uncovered("Codex did not accept the AConsole hooks")
            await unlinked("Codex did not accept the AConsole hooks")
    else:
        server = OpenCodeServer(replace(launch, extra_env=env), strict=approvals.strict)
        if not await server.start():
            approvals.forget(agent)
            uncovered("The OpenCode server of this tab did not start")
            await unlinked("The OpenCode server of this tab did not start")
            return plain, None
        _servers[agent.token] = server
        args = ("--server", server.url)
        own = await usage.open_opencode(server.client())
        if own is not None:
            args = (*args, "--session", own)
        env = (*env, *server.environment())
    return replace(launch, args=args, extra_env=env), agent


def abandon(approvals: BrowserApprovals | None, agent: AgentLaunch | None) -> None:
    if approvals is not None and agent is not None:
        approvals.forget(agent)
        server = _servers.pop(agent.token, None)
        if server is not None:
            _ = asyncio.create_task(server.stop())


def follow_exit(
    approvals: BrowserApprovals | None, agent: AgentLaunch | None, session: PtySession,
    capture: ClaudeQuotaCapture | None, usage: UsageTracker,
) -> asyncio.Task[None]:
    """Serve the CLI until it exits: OpenCode requests and token usage.

    The last usage read needs what the launch owns (the OpenCode server, the
    statusline files), so these are released only after it.
    """
    server = _servers.get(agent.token) if agent is not None else None

    async def watch() -> None:
        if approvals is None or agent is None:
            return
        if server is not None:
            await watch_opencode(approvals, agent, server.client(), session.wait_closed(),
                                 strict=server.strict)
        else:
            _ = await session.wait_closed()
            approvals.forget(agent)

    async def follow() -> None:
        try:
            _ = await asyncio.gather(
                watch(), usage.follow(session.wait_closed()), return_exceptions=True)
        finally:
            if capture is not None:
                capture.close()
            if approvals is not None and agent is not None:
                approvals.forget(agent)
                _ = _servers.pop(agent.token, None)
            if server is not None:
                await server.stop()

    return asyncio.create_task(follow())
