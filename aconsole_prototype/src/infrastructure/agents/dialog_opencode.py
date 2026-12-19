"""OpenCode private server conversation adapter."""

from __future__ import annotations

import asyncio
import base64
import http.client
import os
from typing import final, override
from urllib.parse import quote

from core.errors.aconsole_error import AconsoleError
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_context import context_percent
from infrastructure.agents.dialog_opencode_api import (
    model_id,
    model_variants,
    primary_agents,
    request_sync,
)
from infrastructure.agents.dialog_provider import DialogProvider
from infrastructure.agents.dialog_state import (
    DialogState,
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
        self.models: asyncio.Task[None] | None = None

    async def request(
        self, method: str, path: str, body: JsonValue = None, *, timeout: float = 10
    ) -> JsonValue:
        return await asyncio.to_thread(
            request_sync, self.url, self.auth, method, path, body, timeout=timeout
        )

    @property
    def path(self) -> str:
        return "/api/session/" + quote(self.session, safe="")

    @override
    async def start(self) -> None:
        if not self.session:
            raise ValueError("OpenCode session is unavailable")
        if self.state.provider_id and self.state.provider_id != self.session:
            # The history stays on screen; the agent itself no longer remembers it.
            self.state.error = "OpenCode не нашёл сохранённую сессию: начат новый разговор"
        self.state.provider_id = self.session
        await self.refresh_messages()
        await self.refresh_context()
        await self.refresh_session()
        if not await self.load_models():
            # A fresh server answers with an empty catalog for a second or more.
            self.models = asyncio.create_task(self.retry_models())
        self.state.modes = ["build", "plan"]
        try:
            modes = primary_agents(await self.request("GET", "/api/agent", timeout=4))
            if modes:
                self.state.modes = modes
        except OSError, ValueError, AconsoleError, http.client.HTTPException:
            pass
        self.state.save()

    async def refresh_session(self) -> None:
        """The session's own model, reasoning variant and agent: what the next turn will use."""
        try:
            data = obj(obj(await self.request("GET", self.path, timeout=4)).get("data"))
        except OSError, ValueError, AconsoleError, http.client.HTTPException:
            return
        model = obj(data.get("model"))
        if name := model_id(model):
            self.state.model = name
            variant = text(model.get("variant"))
            self.state.effort = "" if variant == "default" else variant
        if agent := text(data.get("agent")):
            self.state.mode = agent

    async def load_models(self) -> bool:
        try:
            efforts = model_variants(await self.request("GET", "/api/model", timeout=4))
            if not efforts:
                return False
            self.state.efforts = efforts
            if not self.state.model:
                default = obj(await self.request("GET", "/api/model/default", timeout=4))
                self.state.model = model_id(obj(default.get("data")))
        except OSError, ValueError, AconsoleError, http.client.HTTPException:
            return False
        return True

    async def retry_models(self) -> None:
        for _ in range(60):
            await asyncio.sleep(0.5)
            if await self.load_models():
                self.state.save()
                return

    @override
    def submit(self, prompt: str, model: str, effort: str | None, mode: str) -> None:
        self.task = asyncio.create_task(self.turn(prompt, model, effort, mode))

    async def turn(self, prompt: str, model: str, effort: str | None, mode: str) -> None:
        try:
            if mode and mode != self.state.mode:
                _ = await self.request("POST", self.path + "/agent", {"agent": mode})
                self.state.mode = mode
                self.state.save()
            selected = model or self.state.model
            if selected != self.state.model or (effort is not None and effort != self.state.effort):
                provider, _, name = selected.partition("/")
                if not provider or not name:
                    raise ValueError(
                        "Модель OpenCode пока неизвестна: выберите её в списке (provider/model)"
                    )
                reference: dict[str, JsonValue] = {"providerID": provider, "id": name}
                if effort is not None:
                    reference["variant"] = effort or "default"
                _ = await self.request("POST", self.path + "/model", {"model": reference})
                self.state.model = selected
                self.state.effort = effort or ""
                self.state.save()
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
            # Old replies name the model they used, not the one chosen for the next turn:
            # the context window below reports the current one.
            if model and not self.state.model:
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
            if name := model_id(model):
                self.state.model = name
                if "variant" in model:
                    variant = text(model.get("variant"))
                    self.state.effort = "" if variant == "default" else variant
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
        if self.models is not None:
            _ = self.models.cancel()
        if self.task is not None and not self.task.done():
            _ = self.task.cancel()
