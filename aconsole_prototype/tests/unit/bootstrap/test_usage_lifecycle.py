"""Token usage follows the CLI, not the open panel: launch, exit, restart, repeated reads."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from workspace_rig import WorkspaceRig  # pyright: ignore[reportImplicitRelativeImport]

from core.tools.json_text_parser import JsonValue
from infrastructure.agents.usage_log_dto import UsageLogKind, UsageSource

pytestmark = pytest.mark.thread_unsafe

# Reports its session through the statusline, writes one answer and exits at once.
_CLAUDE = """
import json, pathlib, subprocess, sys
here = pathlib.Path(__file__).parent
log = here / "11111111-aaaa.jsonl"
settings = json.loads(sys.argv[sys.argv.index("--settings") + 1])
subprocess.run(settings["statusLine"]["command"], shell=True, stdout=subprocess.DEVNULL,
               input=json.dumps({"session_id": log.stem, "transcript_path": str(log)}).encode())
log.write_text(json.dumps({"type": "assistant", "sessionId": log.stem, "message": {
    "id": "m1", "model": "opus", "stop_reason": "end_turn",
    "usage": {"input_tokens": 1, "output_tokens": 2}}}) + "\\n")
"""

# ``app-server`` lists no hooks to trust; the TUI tells its token and waits.
_CODEX = """
import json, os, pathlib, sys, time
if "app-server" in sys.argv:
    for line in sys.stdin:
        row = json.loads(line)
        if "id" in row:
            print(json.dumps({"id": row["id"], "result": {"data": []}}), flush=True)
    sys.exit()
name = pathlib.Path(f"token-{os.getpid()}")
name.with_suffix(".tmp").write_text(os.environ["ACONSOLE_HOOK_TOKEN"])
name.with_suffix(".tmp").rename(name.with_suffix(".ready"))
time.sleep(60)
"""

# One message in ``oc-root`` and one in its child session, kept in a file between servers.
_OPENCODE = """
import json, pathlib, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
if "serve" not in sys.argv:
    pathlib.Path("tui.json").write_text(json.dumps(sys.argv[1:]))
    sys.exit()
def message(ident):
    return {"id": "m-" + ident, "type": "assistant", "time": {"created": 1, "completed": 2},
            "model": {"providerID": "go", "id": "flash"}, "tokens": {"input": 5, "output": 1,
            "reasoning": 1, "cache": {"read": 10, "write": 0}}}
class Handler(BaseHTTPRequestHandler):
    def reply(self, data):
        raw = json.dumps({"data": data, "cursor": {"next": None}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_POST(self):
        self.reply({"id": "oc-root"})
    def do_GET(self):
        if "/message" in self.path:
            self.reply([message(self.path.split("/")[3])])
        elif "parentID=oc-root" in self.path:
            self.reply([{"id": "oc-child"}])
        else:
            self.reply([])
    def log_message(self, *args):
        pass
port = int(sys.argv[sys.argv.index("--port") + 1])
ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""


async def _until[T](read: Callable[[], Awaitable[T]], wanted: T) -> None:
    """Wait for a background read; on failure show the last value."""
    seen: T | None = None
    try:
        async with asyncio.timeout(20):
            while (seen := await read()) != wanted:
                await asyncio.sleep(0.05)
    except TimeoutError:
        assert seen == wanted


def _rollout(executable: Path, ident: str, *totals: int) -> Path:
    folder = executable.parents[1] / ".codex" / "sessions" / "2026" / "12" / "12"
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / f"rollout-2026-12-12T10-00-00-{ident}.jsonl"
    with log.open("a", encoding="utf-8") as stream:
        for total in totals:
            usage = {"input_tokens": total, "cached_input_tokens": 0, "output_tokens": 0}
            _ = stream.write(json.dumps({"type": "event_msg", "payload": {
                "type": "token_count", "info": {"total_token_usage": {"total_tokens": total},
                                                "last_token_usage": usage}}}) + "\n")
    return log


def test_short_claude_run_is_counted_without_an_open_panel(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = rig.profile("claude", _CLAUDE)
            session = await rig.session("Short", "claude")
            await rig.start(session)
            await _until(lambda: rig.total(session), 3)

    asyncio.run(scenario())


def test_parallel_codex_runs_in_one_folder_keep_their_usage_apart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)

    async def hook(rig: WorkspaceRig, session: str, ident: str, log: Path | None) -> None:
        (launch,) = [item for item in rig.approvals.launches.values()
                     if item.session_id == session]
        payload: dict[str, JsonValue] = {
            "session_id": ident, "transcript_path": None if log is None else str(log)}
        _ = await rig.approvals.hook(launch.token, {"phase": "session", "payload": payload})

    async def scenario() -> tuple[str, str]:
        async with WorkspaceRig(tmp_path) as rig:
            executable = rig.profile("codex", _CODEX)
            first, second = [await rig.session(title, "codex") for title in ("One", "Two")]
            _ = await asyncio.gather(rig.start(first), rig.start(second))
            # The second run reports no path: its log is found by the exact id.
            await hook(rig, second, "id-two", None)
            await hook(rig, first, "id-one", _rollout(executable, "id-one"))
            assert await rig.total(second) is None
            _ = _rollout(executable, "id-two", 200)
            _ = _rollout(executable, "id-one", 10, 25)
            await rig.terminals.stop_sessions(rig.project)
            assert [await rig.total(item) for item in (first, second)] == [35, 200]
            assert await rig.total(first, "project") == 235
            return first, second

    async def restarted(first: str, second: str) -> None:
        async with WorkspaceRig(tmp_path) as rig:
            collector = rig.space.services.usage(await rig.resources())
            await collector.recover()
            assert [await rig.total(item) for item in (first, second)] == [35, 200]

    asyncio.run(restarted(*asyncio.run(scenario())))


def test_opencode_session_and_its_child_are_read_after_a_restart(tmp_path: Path) -> None:
    async def scenario() -> str:
        async with WorkspaceRig(tmp_path) as rig:
            _ = rig.profile("opencode", _OPENCODE)
            session = await rig.session("Open", "opencode")
            await rig.start(session)
            await _until(lambda: rig.total(session), 34)
            arguments = (rig.root / "tui.json").read_text()
            assert arguments.endswith('"--session", "oc-root"]')
            # As if the daemon had died before any read: the binding alone is left.
            await (await rig.resources()).writer.submit(_forget_reads)
            assert await rig.total(session) is None
            return session

    async def restarted(session: str) -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = rig.space.services.usage(await rig.resources())
            await _until(lambda: rig.total(session), 34)

    asyncio.run(restarted(asyncio.run(scenario())))


def _forget_reads(connection: sqlite3.Connection) -> None:
    connection.execute("DELETE FROM token_usage_events").close()
    connection.execute("DELETE FROM usage_sources WHERE provider_session_id = 'oc-child'").close()
    connection.execute(
        "UPDATE usage_sources SET cursor_json = '{}', state = 'linked', is_complete = 0").close()


def _claude_log(path: Path, *idents: str) -> None:
    with path.open("a", encoding="utf-8") as stream:
        for ident in idents:
            _ = stream.write(json.dumps({"type": "assistant", "sessionId": path.stem, "message": {
                "id": ident, "model": "opus", "stop_reason": "end_turn",
                "usage": {"input_tokens": 10, "output_tokens": 0}}}) + "\n")


def test_events_and_position_are_saved_together_or_not_at_all(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = rig.profile("claude", _CLAUDE)
            first, second = [await rig.session(title, "claude") for title in ("One", "Two")]
            log = tmp_path / "log.jsonl"
            source = UsageSource(kind=UsageLogKind.CLAUDE_TRANSCRIPT, provider_session_id="log",
                                 session_id=first, path=str(log))
            resources = await rig.resources()
            collector = rig.space.services.usage(resources)
            await collector.bind(source)
            _claude_log(log, "a", "b")
            await resources.writer.submit(lambda connection: connection.execute(
                """CREATE TRIGGER broken BEFORE UPDATE OF cursor_json ON usage_sources
                BEGIN SELECT RAISE(ABORT, 'injected'); END""").close())
            with pytest.raises(sqlite3.Error, match="injected"):
                _ = await collector.sync(source)
            assert await rig.total(first) is None
            await resources.writer.submit(
                lambda connection: connection.execute("DROP TRIGGER broken").close())
            assert await collector.sync(source)
            assert await collector.sync(source)
            assert await rig.total(first) == 20

            # Resumed in another session: later usage belongs to the new owner.
            _claude_log(log, "c")
            moved = UsageSource(kind=source.kind, provider_session_id="log", session_id=second,
                                path=str(log))
            await collector.bind(moved)
            _claude_log(log, "d", "e")
            assert await collector.sync(moved)
            assert [await rig.total(item) for item in (first, second)] == [30, 20]
            assert await rig.total(first, "project") == 50

    asyncio.run(scenario())


def test_only_confirmed_old_bindings_are_imported(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = rig.profile("claude", _CLAUDE)
            claude, codex, lost = [
                await rig.session(title, "claude") for title in ("Claude", "Codex", "Lost")]
            log = tmp_path / "old.jsonl"
            _claude_log(log, "a", "b")
            for kind, session, path in (("claude", claude, log), ("codex", codex, log),
                                        ("claude", lost, tmp_path / "gone.jsonl")):
                value = json.dumps([{"kind": kind, "path": str(path), "session_id": session}])
                with rig.settings.connection as settings:
                    _ = settings.execute(
                        """INSERT INTO system_settings (key, value_json, updated_at_epoch_ms)
                        VALUES (?, ?, 0)""", (f"usage_sources:{rig.project}:{session}", value))
            collector = rig.space.services.usage(await rig.resources())
            for _ in range(2):
                await collector.recover()
            assert [await rig.total(item) for item in (claude, codex, lost)] == [20, None, None]
            unknown = await rig.panel(codex, "tokens", "session")
            assert "No CLI log is linked" in str(unknown["empty"])
            project = await rig.panel(codex, "tokens", "project")
            assert "No CLI log is linked to: Codex." in str(project["notice"])

    asyncio.run(scenario())
