"""The real structured bridge and PTY lifecycle, using deterministic provider peers."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from infrastructure.agents.dialog_launch import DialogLaunch
from infrastructure.agents.dialog_state import items, obj, read_dialog, text
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.process_wait import terminate_and_reap

pytestmark = pytest.mark.thread_unsafe

_CODEX = """
import json, sys
for line in sys.stdin:
    row = json.loads(line)
    method = row.get('method')
    if 'id' in row:
        result = ({'thread': {'id': 'thread-1'}, 'model': 'gpt-test'}
                  if method.startswith('thread/') else {})
        if method == 'thread/resume' and row['params']['threadId'] != 'thread-1':
            raise RuntimeError('wrong resume')
        print(json.dumps({'id': row['id'], 'result': result}), flush=True)
    if method == 'turn/start':
        for name, params in [
            ('item/started', {'item': {'id': 'tool-1', 'type': 'commandExecution',
                                     'command': 'pwd'}}),
            ('item/completed', {'item': {'id': 'tool-1', 'type': 'commandExecution',
                                       'command': 'pwd', 'aggregatedOutput': '/work'}}),
            ('item/agentMessage/delta', {'itemId': 'answer-1', 'delta': 'hello'}),
            ('turn/completed', {'turn': {'id': 'turn-1', 'status': 'completed'}}),
        ]:
            print(json.dumps({'method': name, 'params': params}), flush=True)
"""
_CLAUDE = """
import json, sys
for line in sys.stdin:
    row = json.loads(line)
    if row.get('type') != 'user': continue
    for event in [
        {'type': 'system', 'subtype': 'init', 'session_id': 'session-1', 'model': 'claude-test'},
        {'type': 'assistant', 'message': {'id': 'msg-1', 'content': [
            {'type': 'tool_use', 'id': 'tool-1', 'name': 'Bash', 'input': {'command': 'pwd'}}]}},
        {'type': 'user', 'message': {'content': [
            {'type': 'tool_result', 'tool_use_id': 'tool-1', 'content': '/work'}]}},
        {'type': 'assistant', 'message': {'id': 'msg-2', 'content': [
            {'type': 'text', 'text': 'hello'}]}},
        {'type': 'result', 'is_error': False},
    ]:
        print(json.dumps(event), flush=True)
"""


@pytest.mark.parametrize(
    ("kind", "script", "provider"),
    [
        ("codex", _CODEX, "thread-1"),
        ("claude", _CLAUDE, "session-1"),
    ],
)
def test_dialog_bridge(tmp_path: Path, kind: str, script: str, provider: str) -> None:
    async def run() -> None:
        executable = tmp_path / kind
        executable.write_text(f"#!{sys.executable}\n" + script)
        executable.chmod(0o700)
        history = tmp_path / "history.json"
        launch = DialogLaunch(tmp_path, executable, kind=kind, history=history)
        session = PtySession(launch, lambda _: None)
        try:
            _ = await session.start()
            async with asyncio.timeout(10):
                while read_dialog(history).get("ready") is not True:
                    await asyncio.sleep(0.025)
                session.write_input(
                    json.dumps({"type": "prompt", "id": "user-1", "text": "test"}).encode() + b"\n"
                )
                while True:
                    snapshot = read_dialog(history)
                    if (
                        snapshot.get("provider_id") == provider
                        and not snapshot.get("busy")
                        and len(items(snapshot.get("entries"))) >= 3
                    ):
                        break
                    await asyncio.sleep(0.025)
            entries = [obj(row) for row in items(snapshot.get("entries"))]
            assert [row["kind"] for row in entries] == ["user", "tool", "assistant"]
            assert text(entries[1].get("output")) == "/work"
            assert entries[2]["text"] == "hello"
        finally:
            child = session.child
            session.close()
            if child is not None:
                await terminate_and_reap(child)
        # A second launch reconnects the same provider and retains the previous conversation.
        restored = PtySession(launch, lambda _: None)
        try:
            _ = await restored.start()
            await asyncio.sleep(0.2)
            assert read_dialog(history).get("provider_id") == provider
            assert len(items(read_dialog(history).get("entries"))) == 3
        finally:
            child = restored.child
            restored.close()
            if child is not None:
                await terminate_and_reap(child)

    asyncio.run(run())


def test_opencode_dialog_bridge(tmp_path: Path) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    from infrastructure.agents.dialog_opencode import OpenCodeDialog
    from infrastructure.agents.dialog_state import DialogState

    class Server(BaseHTTPRequestHandler):
        submitted = False

        def respond(self, value: object) -> None:
            raw = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            _ = self.wfile.write(raw)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            if self.path.endswith("/prompt"):
                assert json.loads(raw) == {"text": "test"}
                Server.submitted = True
            self.respond({})

        def do_GET(self) -> None:  # noqa: N802
            rows = []
            if "/message?" in self.path and Server.submitted:
                rows = [
                    {
                        "id": "msg",
                        "type": "assistant",
                        "model": {"providerID": "go", "id": "test"},
                        "content": [
                            {
                                "type": "tool",
                                "id": "tool",
                                "name": "bash",
                                "state": {
                                    "status": "completed",
                                    "input": {"command": "pwd"},
                                    "content": "/work",
                                },
                            },
                            {"type": "text", "text": "hello"},
                        ],
                    }
                ]
            self.respond({"data": rows})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    async def scenario() -> None:
        state = DialogState(tmp_path / "opencode.json", notify=False)
        adapter = OpenCodeDialog(
            state,
            (),
            ("--server", f"http://127.0.0.1:{server.server_port}", "--session", "session-1"),
        )
        await adapter.start()
        state.ready = True
        await adapter.send("user-1", "test", "")
        assert adapter.task is not None
        await adapter.task
        assert [row["kind"] for row in state.entries.values()] == ["user", "tool", "assistant"]
        assert state.entries["tool"]["output"] == "/work"
        assert state.model == "go/test"
        assert state.provider_id == "session-1"
        assert not state.busy
        await adapter.close()

    try:
        asyncio.run(scenario())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_browser_session_launches_unified_and_native_modes(tmp_path: Path) -> None:
    from uuid import UUID

    from tests.unit.bootstrap.workspace_rig import WorkspaceRig

    from contracts.command_dto import PtyCreateParams, PtyStatusParams

    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = rig.profile("codex", _CODEX)
            session = await rig.session("dialog", "codex")
            created = await rig.terminals.start(
                rig.who, PtyCreateParams(session_id=session, profile_id="codex", unified=True)
            )
            assert "dialog" in created
            ident = created["pty_id"]
            assert isinstance(ident, str)
            async with asyncio.timeout(10):
                while True:
                    reply = await rig.terminals.status(rig.who, PtyStatusParams(session_id=session))
                    projection = reply["dialog"]
                    if isinstance(projection, dict) and projection.get("ready"):
                        break
                    await asyncio.sleep(0.02)
                rig.terminals.write(
                    rig.who, UUID(ident), b'{"type":"prompt","id":"u","text":"test"}\n'
                )
                while True:
                    reply = await rig.terminals.status(rig.who, PtyStatusParams(session_id=session))
                    projection = reply["dialog"]
                    if isinstance(projection, dict) and len(projection.get("entries", [])) == 3:
                        break
                    await asyncio.sleep(0.02)
            await rig.terminals.stop_sessions(rig.project, session)
            restored = await rig.terminals.status(
                rig.who, PtyStatusParams(session_id=session, unified=True)
            )
            assert isinstance(restored["dialog"], dict)
            native = await rig.terminals.start(
                rig.who, PtyCreateParams(session_id=session, unified=False)
            )
            assert "dialog" not in native

    asyncio.run(scenario())
