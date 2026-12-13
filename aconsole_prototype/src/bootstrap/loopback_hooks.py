"""``POST /hooks/approval``: the loopback door for CLI approval hooks.

A hook authenticates with its launch token, never with the browser cookie. A
request that carries ``Origin`` comes from a web page, not from a hook, and is
refused. The response may take minutes: it waits for the person's answer.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from http import HTTPStatus

from bootstrap import loopback_limits as limits
from bootstrap.loopback_http import respond, respond_json
from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue

HOOK_PATH = "/hooks/approval"
_MAX_BODY = 1024 * 1024

type HookHandler = Callable[[str, dict[str, JsonValue]], Awaitable[Mapping[str, str]]]


async def serve_hook(handler: HookHandler | None, reader: asyncio.StreamReader,
                     writer: asyncio.StreamWriter, headers: Mapping[str, str]) -> None:
    token = headers.get("x-aconsole-token", "")
    try:
        length = int(headers.get("content-length", "-1"))
    except ValueError:
        length = -1
    if handler is None or "origin" in headers or not token or not 0 <= length <= _MAX_BODY:
        await respond(writer, HTTPStatus.FORBIDDEN, b"")
        return
    try:
        async with asyncio.timeout(limits.BODY_S):
            raw = await reader.readexactly(length)
        document = JsonSerializer.loads(raw.decode("utf-8"))
    except (asyncio.IncompleteReadError, TimeoutError, UnicodeDecodeError, ValueError,
            AconsoleError):
        document = None
    if not isinstance(document, dict):
        await respond(writer, HTTPStatus.BAD_REQUEST, b"")
        return
    answer = asyncio.ensure_future(handler(token, document))
    # The hook sends nothing more; end of stream means the CLI stopped waiting.
    closed = asyncio.ensure_future(reader.read(1))
    try:
        _ = await asyncio.wait({answer, closed}, return_when=asyncio.FIRST_COMPLETED)
        if answer.done():
            await respond_json(writer, dict(answer.result()))
    finally:
        for task in (answer, closed):
            _ = task.cancel()
        _ = await asyncio.gather(answer, closed, return_exceptions=True)
