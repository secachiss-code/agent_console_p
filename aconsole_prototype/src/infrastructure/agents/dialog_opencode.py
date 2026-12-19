"""OpenCode private server conversation adapter."""

from __future__ import annotations

import asyncio
import base64
import http.client
import os
from typing import final, override
from urllib.parse import quote, urlsplit

import msgspec

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_provider import DialogProvider
from infrastructure.agents.dialog_state import (
    DialogState,
    context_percent,
    detail,
    items,
    obj,
    text,
)


@final
class OpenCodeDialog(DialogProvider):
    def __init__(self, state: DialogState, command: tuple[str, ...], args: tuple[str, ...]) -> None:
        super().__init__(state, command, args)
        self.url = args[args.index("--server") + 1] if "--server" in args else ""
        self.session = args[args.index("--session") + 1] if "--session" in args else ""
        self.auth = base64.b64encode(
            ("opencode:" + os.environ.get("OPENCODE_SERVER_PASSWORD", "")).encode()
        ).decode()
        self.task: asyncio.Task[None] | None = None
        self.forms: set[str] = set()
        self.form_tasks: set[asyncio.Task[None]] = set()

    def request_sync(
        self, method: str, path: str, body: JsonValue = None, *, timeout: float = 10
    ) -> JsonValue:
        url = urlsplit(self.url)
        if url.hostname != "127.0.0.1" or not url.port:
            raise ValueError("OpenCode private server is unavailable")
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=timeout)
        try:
            connection.request(
                method,
                path,
                msgspec.json.encode(body) if body is not None else None,
                {"Authorization": "Basic " + self.auth, "Content-Type": "application/json"},
            )
            result = connection.getresponse()
            raw = result.read()
            if not 200 <= result.status < 300:
                raise ValueError(
                    f"OpenCode HTTP {result.status}: {raw[:500].decode(errors='replace')}"
                )
            return JsonSerializer.loads(raw.decode()) if raw else {}
        finally:
            connection.close()

    async def request(
        self, method: str, path: str, body: JsonValue = None, *, timeout: float = 10
    ) -> JsonValue:
        return await asyncio.to_thread(self.request_sync, method, path, body, timeout=timeout)

    @property
    def path(self) -> str:
        return "/api/session/" + quote(self.session, safe="")

    @override
    async def start(self) -> None:
        if not self.session:
            raise ValueError("OpenCode session is unavailable")
        if self.state.provider_id and self.state.provider_id != self.session:
            raise ValueError("OpenCode could not resume the saved session")
        self.state.provider_id = self.session
        await self.refresh_messages()
        await self.refresh_context()
        self.state.save()

    @override
    async def send(self, ident: str, prompt: str, model: str) -> None:
        if not ident or not prompt or not self.state.ready or not self.state.prompt(ident, prompt):
            return
        self.task = asyncio.create_task(self.turn(prompt, model))

    async def turn(self, prompt: str, model: str) -> None:
        try:
            if model and model != self.state.model:
                provider, sep, name = model.partition("/")
                if not sep:
                    raise ValueError("OpenCode model must be provider/model")
                _ = await self.request(
                    "POST", self.path + "/model", {"model": {"providerID": provider, "id": name}}
                )
            _ = await self.request("POST", self.path + "/prompt", {"text": prompt})
            path = "/api/experimental/session/" + quote(self.session, safe="") + "/wait"
            while True:
                await self.refresh_messages()
                await self.refresh_forms()
                try:
                    _ = await self.request("POST", path, timeout=0.7)
                    break
                except TimeoutError:
                    continue
            await self.refresh_messages()
            await self.refresh_context()
            self.finish()
        except (OSError, ValueError, http.client.HTTPException, AconsoleError) as error:
            self.finish(str(error))

    async def refresh_messages(self) -> None:
        page = obj(await self.request("GET", self.path + "/message?limit=100&order=desc"))
        for value in reversed(items(page.get("data"))):
            row = obj(value)
            ident = text(row.get("id"))
            if not ident or row.get("type") != "assistant":
                continue
            model = obj(row.get("model"))
            if model:
                self.state.model = "/".join(
                    filter(None, (text(model.get("providerID")), text(model.get("id"))))
                )
            for index, part in enumerate(items(row.get("content"))):
                block = obj(part)
                kind = block.get("type")
                if kind == "text":
                    self.state.put(f"{ident}:{index}", "assistant", text(block.get("text")))
                elif kind == "tool":
                    state = obj(block.get("state"))
                    status = text(state.get("status"))
                    self.state.put(
                        text(block.get("id")) or f"{ident}:{index}",
                        "tool",
                        detail(state.get("input")),
                        name=text(block.get("name")),
                        status="running"
                        if status in ("streaming", "running")
                        else "failed"
                        if status == "error"
                        else "completed",
                        output=detail(state.get("content") or state.get("error")),
                    )

    async def refresh_context(self) -> None:
        try:
            path = "/api/experimental/session/" + quote(self.session, safe="") + "/context/usage"
            response = obj(await self.request("GET", path))
            window = obj((obj(response.get("data")) or response).get("window"))
            self.state.context = context_percent(window.get("measured"), window.get("limit"))
            model = obj(window.get("model"))
            if model:
                self.state.model = "/".join(
                    filter(None, (text(model.get("providerID")), text(model.get("id"))))
                )
        except OSError, ValueError, AconsoleError, http.client.HTTPException:
            self.state.context = None

    async def refresh_forms(self) -> None:
        page = obj(await self.request("GET", self.path + "/form"))
        for value in items(page.get("data")):
            form = obj(value)
            ident = text(form.get("id"))
            if ident and ident not in self.forms:
                self.forms.add(ident)
                task = asyncio.create_task(self.reply_form(ident, form))
                self.form_tasks.add(task)
                task.add_done_callback(self.form_tasks.discard)

    async def reply_form(self, ident: str, form: dict[str, JsonValue]) -> None:
        try:
            answer = await self.ask("Вопрос OpenCode", form)
            _ = await self.request(
                "POST", self.path + "/form/" + quote(ident, safe="") + "/reply", {"answer": answer}
            )
        except (OSError, ValueError, AconsoleError) as error:
            self.state.error = str(error)
            self.state.save()
            self.forms.discard(ident)

    @override
    async def interrupt(self) -> None:
        _ = await self.request("POST", self.path + "/interrupt", {})

    @override
    async def close(self) -> None:
        await super().close()
        for task in self.form_tasks:
            _ = task.cancel()
        if self.task is not None and not self.task.done():
            _ = self.task.cancel()
