"""A private door to the project state and the web models for one CLI launch.

Each launch gets its own folder with a Unix socket, the ``aconsole`` command and
the skills. Project and session are fixed here, never taken from a request. The
door closes with the launch: when the CLI exits, when its session is archived
or deleted, and when the project is switched.
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import final

import msgspec

from application.use_cases.read_project_state import ReadProjectState
from bootstrap.agent_web import AgentWeb
from bootstrap.approval_card_dto import AgentLaunch
from bootstrap.context_economy import ContextEconomy
from bootstrap.project_answer_etag import Answer, conditional
from contracts.project_state_dto import (
    FileQuery,
    FindingsQuery,
    ProjectStatus,
    RunsQuery,
)
from contracts.project_tools import DECODERS, DESCRIPTIONS
from contracts.project_unchanged_dto import Unchanged
from contracts.web_tool_dto import WEB_QUERIES
from core.errors.aconsole_error import AconsoleError
from infrastructure.agents.approval_hook_launch import agent_kind
from infrastructure.agents.project_client_launch import SOCKET, install_client
from infrastructure.pty.local_pty_launch import LocalPtyLaunch

_LOG = logging.getLogger(__name__)
_MAX_REQUEST = 256 * 1024
_HINT = "Read details with the aconsole MCP methods or `aconsole project findings`."


class _Request(msgspec.Struct):
    method: str
    params: msgspec.Raw


_REQUEST = msgspec.json.Decoder(_Request)


@final
class ProjectAccess:
    def __init__(self, read: ReadProjectState, session_id: str, kind: str,
                 web: AgentWeb | None = None, economy: ContextEconomy | None = None) -> None:
        """``kind``: ``full`` for a CLI that takes the methods and skills, else ``commands``.

        ``economy`` chooses the default detail of findings and file answers and
        records the size of every project answer the agent receives.
        """
        self.kind = kind
        self._economy = economy
        self.agent: AgentLaunch | None = None
        """The approval handle of the CLI, once it has one."""
        self._read = read
        self._web = web
        self._session = session_id
        self._server: asyncio.Server | None = None
        self._told: tuple[object, ...] | None = None
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        self._directory = TemporaryDirectory(prefix="aconsole-cli-", dir=runtime or None)
        self.folder = Path(self._directory.name)

    async def open(self) -> None:
        install_client(self.folder)
        path = self.folder / SOCKET
        self._server = await asyncio.start_unix_server(self._serve, path, limit=_MAX_REQUEST)
        path.chmod(0o600)

    def close(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()
            server.close_clients()
        self._directory.cleanup()

    def environment(self) -> tuple[tuple[str, str], ...]:
        """Let the shell of the CLI find the ``aconsole`` command."""
        return (("PATH", f"{self.folder}:{os.environ.get('PATH', os.defpath)}"),)

    async def prompt_context(self) -> str:
        """A short note for the model, only when something it should know has changed."""
        status = await self._read.status(self._session)
        facts = _facts(status)
        if facts == self._told or (status.freshness.health == "updating"
                                   and self._told is not None and facts[1:] == self._told[1:]):
            return ""
        self._told = facts
        return _note(status)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while line := await reader.readline():
                writer.write(await self._answer(line) + b"\n")
                await writer.drain()
        except (ConnectionError, ValueError):
            pass
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()

    async def _answer(self, line: bytes) -> bytes:
        try:
            request = _REQUEST.decode(line)
            result = await self._call(request)
            answer = msgspec.json.encode({"result": result})
            if self._economy is not None and request.method.startswith("project_"):
                await self._economy.delivered(
                    request.method, getattr(result, "detail", "full"), len(answer),
                    bool(getattr(result, "truncated", False)),
                    unchanged=isinstance(result, Unchanged))
            return answer
        except msgspec.DecodeError as error:
            message = f"Invalid request: {error}"
        except AconsoleError as error:
            message = f"{error.message}. {error.hint}" if error.hint else error.message
        except Exception:
            _LOG.exception("could not answer the CLI of session %s", self._session)
            message = "AConsole could not read the project state"
        return msgspec.json.encode({"error": message})

    async def _call(self, request: _Request) -> object:
        if self._server is None:
            raise msgspec.ValidationError("access has ended")
        if request.method == "describe":
            return DESCRIPTIONS
        if request.method not in DECODERS:
            raise msgspec.ValidationError("unknown method")
        query = DECODERS[request.method].decode(request.params)
        if isinstance(query, WEB_QUERIES):
            if self._web is None:
                raise msgspec.ValidationError("web models are not available to this terminal")
            return await self._web.call(self.agent, query)
        detail = "full" if self._economy is None else self._economy.default_detail()
        if isinstance(query, FindingsQuery):
            found: Answer = await self._read.findings(self._session, query, default=detail)
        elif isinstance(query, RunsQuery):
            found = await self._read.runs(self._session, query)
        elif isinstance(query, FileQuery):
            found = await self._read.file_context(self._session, query, default=detail)
        else:
            found = await self._read.status(self._session)
        return conditional(self._session, request.method, query, found, self._economy)


async def open_access(
    read: ReadProjectState, session_id: str, launch: LocalPtyLaunch | None, profile: str,
    executable: Path, web: AgentWeb | None = None, economy: ContextEconomy | None = None,
) -> ProjectAccess | None:
    """``None`` for a CLI on the far side of a container, which cannot reach the socket."""
    if launch is not None and launch.on_host:
        return None
    full = launch is not None and agent_kind(executable, profile) is not None
    access = ProjectAccess(read, session_id, "full" if full else "commands", web, economy)
    try:
        await access.open()
    except OSError:
        _LOG.exception("the project state is unavailable to session %s", session_id)
        access.close()
        return None
    return access


def _facts(status: ProjectStatus) -> tuple[object, ...]:
    """What is worth a new note; a check in progress alone is not."""
    session = status.session
    return (status.freshness.health, status.failed_checks, len(status.checks),
            None if session is None else (session.appeared, session.errors, session.warnings))


def _note(status: ProjectStatus) -> str:
    """Counts only: texts of tools and files never enter the prompt by themselves."""
    fresh, totals, session = status.freshness, status.totals, status.session
    checked = sum(check.checked for check in status.checks)
    waiting = sum(check.pending + check.failed for check in status.checks)
    parts = [f"AConsole project state, revision {fresh.revision}: {fresh.health}.",
             f"Coverage: {status.coverage.files} files indexed, {checked} check scopes fresh, "
             + f"{waiting} not checked, {status.failed_checks} failed checks.",
             f"Findings: {totals.errors} errors, {totals.warnings} warnings."]
    if session is not None and session.started_revision is not None:
        parts.append(f"Appeared since this session started: {session.appeared}.")
    return " ".join((*parts, _HINT))
