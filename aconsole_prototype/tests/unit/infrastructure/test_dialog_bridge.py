"""The real structured bridge and PTY lifecycle, using deterministic provider peers."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_files import read_dialog, read_dialog_cached
from infrastructure.agents.dialog_launch import DialogLaunch
from infrastructure.agents.dialog_state import DialogState
from infrastructure.agents.dialog_values import items, obj, text
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.process_wait import terminate_and_reap

pytestmark = pytest.mark.thread_unsafe


def _dialog(reply: dict[str, object]) -> dict[str, JsonValue]:
    return obj(JsonSerializer.loads(json.dumps(reply["dialog"], default=str)))

_CODEX = """
import json, sys
for line in sys.stdin:
    row = json.loads(line)
    method = row.get('method')
    if 'id' in row:
        result = ({'thread': {'id': 'thread-1'}, 'model': 'gpt-test'}
                  if method.startswith('thread/') else {})
        if method == 'model/list':
            result = {'data': [{'id': 'gpt-test', 'model': 'gpt-test',
                                'supportedReasoningEfforts': [
                                    {'reasoningEffort': 'medium'}, {'reasoningEffort': 'high'}],
                                'defaultReasoningEffort': 'medium'}]}
        if method == 'thread/resume' and row['params']['threadId'] != 'thread-1':
            raise RuntimeError('wrong resume')
        print(json.dumps({'id': row['id'], 'result': result}), flush=True)
    if method == 'turn/start':
        params = row['params']
        prompt = params['input'][0]['text']
        if prompt in ('reason', 'reset'):
            mode = params['collaborationMode']
            assert mode['mode'] == ('plan' if prompt == 'reason' else 'default')
            assert mode['settings'] == {
                'model': 'gpt-test', 'developer_instructions': None,
                'reasoning_effort': ('high' if prompt == 'reason' else 'medium'),
            }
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
effort = 'unset'
mode = 'unset'
for line in sys.stdin:
    row = json.loads(line)
    if row.get('type') == 'control_request':
        request = row['request']
        if request['subtype'] == 'set_permission_mode':
            mode = request['mode']
        else:
            assert request['subtype'] == 'apply_flag_settings'
            effort = request['settings']['effortLevel']
        print(json.dumps({'type': 'control_response', 'response': {
            'subtype': 'success', 'request_id': row['request_id']}}), flush=True)
        continue
    if row.get('type') != 'user': continue
    prompt = row['message']['content'][0]['text']
    if prompt in ('reason', 'reset'):
        assert effort == ('high' if prompt == 'reason' else None)
        assert mode == ('plan' if prompt == 'reason' else 'default')
    for event in [
        {'type': 'system', 'subtype': 'init', 'session_id': 'session-1', 'model': 'claude-test'},
        {'type': 'assistant', 'message': {'id': 'msg-1', 'content': [
            {'type': 'tool_use', 'id': 'tool-1', 'name': 'Bash', 'input': {'command': 'pwd'}}]}},
        {'type': 'user', 'message': {'content': [
            {'type': 'tool_result', 'tool_use_id': 'tool-1', 'content': '/work'}]}},
        # As the real CLI: a thinking block streams first, so the text streams at index 1,
        # and the final message carries the text block alone (list position 0).
        {'type': 'stream_event', 'event': {'type': 'message_start', 'message': {'id': 'msg-2'}}},
        {'type': 'stream_event', 'event': {'type': 'content_block_start', 'index': 1,
                                           'content_block': {'type': 'text', 'text': ''}}},
        {'type': 'stream_event', 'event': {'type': 'content_block_delta', 'index': 1,
                                           'delta': {'type': 'text_delta', 'text': 'hello'}}},
        {'type': 'assistant', 'message': {'id': 'msg-2', 'content': [
            {'type': 'text', 'text': 'hello'}]}},
        # Fractions with a zero after the point: the end of every real turn.
        {'type': 'result', 'is_error': False, 'total_cost_usd': 0.06623520000000001,
         'modelUsage': {'claude-test': {'contextWindow': 1000000, 'costUSD': 0.05}}},
    ]:
        print(json.dumps(event), flush=True)
"""


def test_cached_dialog_snapshot_follows_saves(tmp_path: Path) -> None:
    path = tmp_path / "cached.json"
    state = DialogState(path, notify=False)
    first = read_dialog_cached(path)
    first["busy"] = True
    assert read_dialog_cached(path)["busy"] is False
    assert state.prompt("user-1", "hello")
    assert read_dialog_cached(path)["busy"] is True
    assert len(items(read_dialog_cached(path).get("entries"))) == 1
    path.unlink()
    assert read_dialog_cached(path) == {}


def test_dialog_activity_timestamps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = 1_800_000_000_000
    monkeypatch.setattr("infrastructure.agents.dialog_state.time_ns", lambda: clock * 1_000_000)
    path = tmp_path / "activity.json"
    state = DialogState(path, notify=False)
    assert state.prompt("user-1", "test")
    started = clock
    assert read_dialog(path)["started_at_ms"] == started
    assert read_dialog(path)["last_output_at_ms"] is None

    clock += 3000
    state.put("tool-1", "tool", "reading", status="running")
    first_output = clock
    clock += 2000
    state.put("tool-1", "tool", "reading", status="running")
    state.save()
    assert read_dialog(path)["started_at_ms"] == started
    assert read_dialog(path)["last_output_at_ms"] == first_output
    state.put("tool-1", "tool", "done")
    assert read_dialog(path)["last_output_at_ms"] == clock

    state.finish("Остановлено")
    assert read_dialog(path)["started_at_ms"] is None
    assert read_dialog(path)["last_output_at_ms"] is None
    assert state.prompt("user-2", "next")
    assert read_dialog(path)["started_at_ms"] == clock
    assert read_dialog(path)["last_output_at_ms"] is None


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
        _ = executable.write_text(f"#!{sys.executable}\n" + script)
        executable.chmod(0o700)
        history = tmp_path / "history.json"
        launch = DialogLaunch(tmp_path, executable, kind=kind, history=history)
        session = PtySession(launch, lambda _: None)
        try:
            _ = await session.start()
            async with asyncio.timeout(10):
                while read_dialog(history).get("ready") is not True:
                    await asyncio.sleep(0.025)
                levels = obj(read_dialog(history).get("efforts"))
                assert "high" in items(levels.get("gpt-test" if kind == "codex" else "*"))
                session.write_input(
                    b'{"type":"prompt","id":"user-1","text":"reason","effort":"high","mode":"plan"}\n'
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
            assert snapshot["effort"] == "high"
            assert snapshot["mode"] == "plan"
            session.write_input(
                b'{"type":"prompt","id":"user-2","text":"reset","effort":"","mode":"default"}\n'
            )
            async with asyncio.timeout(10):
                while not (
                    (snapshot := read_dialog(history)).get("effort") == ""
                    and not snapshot.get("busy")
                ):
                    await asyncio.sleep(0.025)
            assert not snapshot["error"]
            assert snapshot["mode"] == "default"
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
            assert len(items(read_dialog(history).get("entries"))) == 4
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

    class Server(BaseHTTPRequestHandler):
        submitted: bool = False
        variants: list[str] = []
        agents: list[str] = []
        catalog_reads: int = 0

        def respond(self, value: object) -> None:
            raw = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            _ = self.wfile.write(raw)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            if self.path.endswith("/model"):
                model = obj(obj(JsonSerializer.loads(raw.decode())).get("model"))
                assert (model["providerID"], model["id"]) == ("go", "test")
                Server.variants.append(text(model.get("variant")))
            elif self.path.endswith("/agent"):
                Server.agents.append(text(obj(JsonSerializer.loads(raw.decode())).get("agent")))
            elif self.path.endswith("/prompt"):
                assert json.loads(raw) == {"text": "test"}
                Server.submitted = True
            self.respond({})

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/agent":
                self.respond(
                    {
                        "data": [
                            {"id": "build", "mode": "primary"},
                            {"id": "custom", "mode": "all"},
                            {"id": "explore", "mode": "subagent"},
                            {"id": "internal", "mode": "all", "hidden": True},
                        ]
                    }
                )
                return
            if self.path == "/api/model":
                Server.catalog_reads += 1
                # A fresh OpenCode server answers with an empty catalog at first.
                self.respond(
                    {"data": []}
                    if Server.catalog_reads == 1
                    else {
                        "data": [{"providerID": "go", "id": "test", "variants": [{"id": "high"}]}]
                    }
                )
                return
            if self.path == "/api/session/session-1":
                self.respond(
                    {
                        "data": {
                            "id": "session-1",
                            "agent": "custom",
                            "model": {"providerID": "go", "id": "test", "variant": "high"},
                        }
                    }
                )
                return
            if self.path == "/api/model/default":
                self.respond({"data": {"providerID": "go", "id": "test"}})
                return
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
        # The session's own variant and agent are shown before the first turn.
        assert (state.model, state.effort, state.mode) == ("go/test", "high", "custom")
        assert state.efforts == {}
        assert adapter.models is not None
        await adapter.models
        assert state.efforts == {"go/test": ["high"]}
        assert state.modes == ["build", "custom"]
        state.effort, state.mode = "", ""
        await adapter.send("user-1", "test", "", "high", "custom")
        assert adapter.task is not None
        await adapter.task
        assert [row["kind"] for row in state.entries.values()] == ["user", "tool", "assistant"]
        assert state.entries["tool"]["output"] == "/work"
        assert state.model == "go/test"
        assert state.provider_id == "session-1"
        assert not state.busy
        assert state.effort == "high"
        assert state.mode == "custom"
        await adapter.send("user-2", "test", "", "", "build")
        await adapter.task
        assert state.effort == ""
        assert state.mode == "build"
        await adapter.send("user-3", "test", "", "unsupported")
        assert state.error.endswith("unsupported")
        assert Server.variants == ["high", "default"]
        await adapter.send("user-4", "test", "", mode="explore")
        assert state.error.endswith("explore")
        assert Server.agents == ["custom", "build"]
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
                    if _dialog(reply).get("ready"):
                        break
                    await asyncio.sleep(0.02)
                rig.terminals.write(
                    rig.who, UUID(ident), b'{"type":"prompt","id":"u","text":"test"}\n'
                )
                while True:
                    reply = await rig.terminals.status(rig.who, PtyStatusParams(session_id=session))
                    if len(items(_dialog(reply).get("entries"))) == 3:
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


def test_claude_alias_is_switched_once(tmp_path: Path) -> None:
    """ "haiku" comes back as the full model id; sending it again must not switch again."""
    from infrastructure.agents.dialog_claude import ClaudeDialog

    async def run() -> None:
        state = DialogState(tmp_path / "alias.json", notify=False)
        dialog = ClaudeDialog(state, ("claude",), ())
        switched: list[str] = []

        async def setting(request: dict[str, object]) -> None:
            switched.append(str(request.get("model")))

        async def write(_: object) -> None:
            return None

        dialog.setting = setting  # pyright: ignore[reportAttributeAccessIssue]
        dialog.write = write  # pyright: ignore[reportAttributeAccessIssue]
        await dialog.run_turn("a", "haiku", None, "")
        state.model = "claude-haiku-5-5"  # as the next assistant message reports it
        await dialog.run_turn("b", "haiku", None, "")
        await dialog.run_turn("c", "opus", None, "")
        assert switched == ["haiku", "opus"]

    asyncio.run(run())


@pytest.mark.parametrize("kind", ["codex", "claude"])
def test_cli_that_exits_at_start_reports_its_reason(tmp_path: Path, kind: str) -> None:
    """No 45 s wait for a dead CLI, no empty error, no conversation that looks alive."""

    async def run() -> None:
        executable = tmp_path / kind
        _ = executable.write_text(
            f"#!{sys.executable}\nimport sys\n"
            + "sys.stderr.write('Error: bad setting\\n')\nsys.exit(2)\n"
        )
        executable.chmod(0o700)
        history = tmp_path / "dead.json"
        session = PtySession(
            DialogLaunch(tmp_path, executable, kind=kind, history=history), lambda _: None
        )
        try:
            _ = await session.start()
            async with asyncio.timeout(10):
                while "bad setting" not in text(read_dialog(history).get("error")):
                    await asyncio.sleep(0.025)
                _ = await session.wait_closed()
            assert read_dialog(history).get("ready") is False
        finally:
            child = session.child
            session.close()
            if child is not None:
                await terminate_and_reap(child)

    asyncio.run(run())
