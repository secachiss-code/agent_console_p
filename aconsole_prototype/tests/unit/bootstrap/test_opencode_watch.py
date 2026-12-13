"""The OpenCode watcher against a real HTTP server that can fail."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import cast, final, override

import pytest

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_approval_rpc import ApprovalRpc
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.opencode_approval_watch import watch_opencode
from bootstrap.settings_lease import SettingsLease
from contracts.approval_command_dto import ApprovalAnswerParams
from core.errors.aconsole_error import AconsoleError
from infrastructure.agents.opencode_permission_client import OpenCodePermissions

pytestmark = pytest.mark.thread_unsafe


@final
class _Server:
    def __init__(self) -> None:
        self.requests: list[dict[str, object]] = []
        self.replies: list[str] = []
        self.broken_list = False
        self.broken_reply = False
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self._send(500 if owner.broken_list else 200, {"data": owner.requests})

            def do_POST(self) -> None:  # noqa: N802
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                if owner.broken_reply:
                    self._send(500, {})
                    return
                owner.replies.append(raw.decode())
                owner.requests = []
                self._send(200, {})

            def _send(self, status: int, body: object) -> None:
                self.send_response(status)
                self.end_headers()
                _ = self.wfile.write(json.dumps(body).encode())

            @override
            def log_message(self, format: str, *args: object) -> None:
                return

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def client(self) -> OpenCodePermissions:
        return OpenCodePermissions.direct(f"http://127.0.0.1:{self.http.server_port}", "x")


async def _until(check: Callable[[], object]) -> None:
    async with asyncio.timeout(10):
        while not check():
            await asyncio.sleep(0.02)


def test_lost_connection_and_unconfirmed_reply_keep_the_request() -> None:
    server = _Server()
    connection = sqlite3.connect(":memory:")
    _ = connection.execute(
        "CREATE TABLE system_settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL, "
        + "rev INTEGER NOT NULL DEFAULT 0, updated_at_epoch_ms INTEGER NOT NULL)")
    service = BrowserApprovals(SettingsLease.adopt_connection(connection))
    rpc = ApprovalRpc(service)
    item: dict[str, object] = {"id": "r1", "sessionID": "o1", "action": "shell",
                               "resources": ["make"]}

    def params() -> ApprovalAnswerParams:
        rows = cast("list[dict[str, object]]", rpc.pending(Principal("prj"), None)["requests"])
        return ApprovalAnswerParams(approval_id=str(rows[0]["id"]), decision="allow")

    async def scenario() -> None:
        launch = service.register("prj", "s1", "opencode", "/p")
        closed: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        watcher = asyncio.create_task(watch_opencode(service, launch, server.client(), closed))
        server.requests = [item]
        await _until(lambda: service.queue.cards)

        server.broken_list = True
        await _until(lambda: service.coverage["prj", "s1"].state == "lost")
        assert len(service.queue.cards) == 1
        server.broken_list = False
        await _until(lambda: service.coverage["prj", "s1"].state == "active")
        assert len(service.queue.cards) == 1

        server.broken_reply = True
        with pytest.raises(AconsoleError, match="Try again"):
            _ = await rpc.answer(Principal("prj"), params())
        assert len(service.queue.cards) == 1
        server.broken_reply = False
        _ = await rpc.answer(Principal("prj"), params())
        assert not service.queue.cards
        assert server.replies == ['{"decision": "once"}']

        # Answered in the terminal: the request disappears from a good list.
        server.requests = [{**item, "id": "r2"}]
        await _until(lambda: service.queue.cards)
        server.requests = []
        await _until(lambda: not service.queue.cards)
        closed.set_result(None)
        await watcher
        assert [entry.by for entry in service.queue.log] == ["terminal", "person"]
        assert len(server.replies) == 1

    try:
        asyncio.run(scenario())
    finally:
        server.http.shutdown()
