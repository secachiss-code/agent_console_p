"""Common conversation contract and native permission prompts."""

from __future__ import annotations

import asyncio
import http.client
import os
from abc import ABC, abstractmethod
from urllib.parse import urlsplit

import msgspec

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_state import DialogState
from infrastructure.agents.dialog_values import new_id, obj, text


async def policy_decision(agent: str, name: str, payload: dict[str, JsonValue]) -> str:
    """Use the same policy endpoint as native CLI hooks before falling back to a native question."""
    url = os.environ.get("ACONSOLE_HOOK_URL", "")
    token = os.environ.get("ACONSOLE_HOOK_TOKEN", "")
    if not url.startswith("http://127.0.0.1:") or not token:
        return ""

    def ask() -> str:
        endpoint = urlsplit(url)
        if endpoint.hostname != "127.0.0.1" or endpoint.port is None:
            return ""
        connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=880)
        try:
            data = msgspec.json.encode(
                {
                    "phase": "permission",
                    "agent": agent,
                    "payload": {"tool_name": name, "tool_input": payload, "cwd": os.getcwd()},
                }
            )
            connection.request(
                "POST",
                endpoint.path,
                data,
                {"Content-Type": "application/json", "X-Aconsole-Token": token},
            )
            with connection.getresponse() as response:
                if 200 <= response.status < 300:
                    return text(obj(JsonSerializer.loads(response.read().decode())).get("decision"))
            return ""
        except OSError, AconsoleError, http.client.HTTPException:
            return ""
        finally:
            connection.close()

    return await asyncio.to_thread(ask)


class DialogProvider(ABC):
    def __init__(self, state: DialogState, command: tuple[str, ...], args: tuple[str, ...]) -> None:
        self.state: DialogState = state
        self.command: tuple[str, ...] = command
        self.args: tuple[str, ...] = args
        self.requests: dict[str, asyncio.Future[JsonValue]] = {}

    @abstractmethod
    async def start(self) -> None: ...

    def alive(self) -> bool:
        """False once the CLI behind the conversation is gone."""
        return True

    async def send(
        self, ident: str, prompt: str, model: str, effort: str | None = None, mode: str = ""
    ) -> None:
        if not ident or not prompt or not self.state.ready or not self.state.prompt(ident, prompt):
            return
        levels = self.state.efforts.get(model or self.state.model, self.state.efforts.get("*", []))
        if effort and effort not in levels:
            self.finish(f"Недоступный уровень рассуждений: {effort}")
            return
        if mode and mode not in self.state.modes:
            self.finish(f"Недоступный режим агента: {mode}")
            return
        self.submit(prompt, model, effort, mode)

    @abstractmethod
    def submit(self, prompt: str, model: str, effort: str | None, mode: str) -> None: ...

    @abstractmethod
    async def interrupt(self) -> None: ...

    def finish(self, error: str = "") -> None:
        for request in self.requests.values():
            _ = request.cancel()
        self.state.finish(error)

    async def close(self) -> None:
        for request in self.requests.values():
            _ = request.cancel()

    async def answer(self, ident: str, value: JsonValue) -> None:
        request = self.requests.get(ident)
        if request is not None and not request.done():
            request.set_result(value)

    async def ask(self, title: str, payload: JsonValue, *, approval: bool = False) -> JsonValue:
        ident = new_id()
        future: asyncio.Future[JsonValue] = asyncio.get_running_loop().create_future()
        self.requests[ident] = future
        self.state.pending[ident] = {"title": title, "payload": payload, "approval": approval}
        self.state.save()
        try:
            return await future
        finally:
            _ = self.requests.pop(ident, None)
            _ = self.state.pending.pop(ident, None)
            self.state.save()
