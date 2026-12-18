"""A CLI reads its own project through the launch's command, MCP server and hook."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import cast

import pytest
from workspace_rig import WorkspaceRig  # pyright: ignore[reportImplicitRelativeImport]

from bootstrap.project_access import ProjectAccess
from core.tools.json_text_parser import JsonValue
from infrastructure.extensions.worker_runtime import system_runtime
from infrastructure.persistence.context_delivery_store import set_context_economy
from infrastructure.runtime.execution_services import ExecutionServices
from infrastructure.runtime.isolated_launcher import ChildStdio

_PROMPT: dict[str, JsonValue] = {"phase": "prompt", "payload": {}}
pytestmark = pytest.mark.thread_unsafe

# Stores what the launch gave it and waits.
_CLI = """
import json, os, pathlib, sys, time
if "app-server" in sys.argv:
    sys.exit(1)
out = pathlib.Path(sys.argv[0]).with_name("launch.json")
out.with_suffix(".tmp").write_text(json.dumps({"args": sys.argv[1:], "path": os.environ["PATH"]}))
out.with_suffix(".tmp").rename(out)
time.sleep(60)
"""


async def _launch(rig: WorkspaceRig, name: str) -> tuple[str, dict[str, object], Path]:
    record = rig.profile(name, _CLI).with_name("launch.json")
    session = await rig.session(name, name)
    await rig.start(session)
    async with asyncio.timeout(10):
        while not record.exists():
            await asyncio.sleep(0.02)
    launch = cast("dict[str, object]", json.loads(record.read_bytes()))
    record.unlink()
    return session, launch, Path(str(launch["path"]).split(":")[0])


async def _run(folder: Path, *args: str, stdin: str = "") -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        folder / "aconsole", *args, stdin=-1, stdout=-1, stderr=-1)
    out, err = await process.communicate(stdin.encode())
    return process.returncode or 0, out.decode(), err.decode()


def _json(text: str) -> dict[str, object]:
    return cast("dict[str, object]", json.loads(text))


def test_command_and_mcp_answer_for_this_project_only(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = (rig.root / "a.py").write_text("def here() -> None: ...\n", encoding="utf-8")
            _ = (tmp_path / "secret.py").write_text("x = 1\n", encoding="utf-8")
            session, _, folder = await _launch(rig, "claude")
            assert folder.stat().st_mode & 0o777 == 0o700

            code, out, err = await _run(folder, "project", "status")
            assert (code, err) == (0, "")
            assert cast("dict[str, object]", _json(out)["session"])["session_id"] == session
            code, out, _ = await _run(folder, "project", "file-context", "a.py")
            assert code == 0 and "here" in out and "digest" in out
            for path in ("../secret.py", str(tmp_path / "secret.py")):
                code, _, err = await _run(folder, "project", "file-context", path)
                assert code != 0 and err
            code, out, _ = await _run(folder, "skills", "aconsole-diagnostics")
            assert code == 0 and "project_check_runs" in out

            messages = [
                {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"method": "notifications/initialized"},
                {"id": 2, "method": "tools/list"},
                {"id": 3, "method": "tools/call", "params": {"name": "project_status"}},
                {"id": 4, "method": "tools/call", "params": {
                    "name": "project_findings", "arguments": {"session_id": "other"}}},
                {"id": 5, "method": "tools/call", "params": {"name": "analysis.run"}},
                {"id": 6, "method": "resources/list"},
            ]
            _, out, _ = await _run(folder, "mcp", stdin="".join(
                json.dumps({"jsonrpc": "2.0", **message}) + "\n" for message in messages))
            replies = {reply["id"]: reply for reply in map(_json, out.splitlines())}
            assert sorted(cast("dict[int, object]", replies)) == [1, 2, 3, 4, 5, 6]
            tools = cast("dict[str, list[dict[str, object]]]", replies[2]["result"])["tools"]
            assert [tool["name"] for tool in tools] == [
                "project_status", "project_findings", "project_check_runs",
                "project_file_context", "web_sites", "web_ask", "web_wait", "web_dialogs",
                "web_read", "web_delete"]
            failed = [cast("dict[str, object]", replies[number]["result"])["isError"]
                      for number in (3, 4, 5)]
            assert failed == [False, True, True]
            assert "error" in replies[6]

    asyncio.run(scenario())


@pytest.mark.parametrize("ending", ["stop", "project"])
def test_access_ends_with_the_launch(tmp_path: Path, ending: str) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            session, _, folder = await _launch(rig, "claude")
            reader, writer = await asyncio.open_unix_connection(folder / "project.sock")
            request = b'{"method":"project_status","params":{}}\n'
            writer.write(request)
            assert b"result" in await reader.readline()
            await rig.terminals.stop_sessions(rig.project, session if ending == "stop" else None)
            async with asyncio.timeout(5):
                while folder.exists():
                    await asyncio.sleep(0.02)
                # A connection that was open before is cut as well.
                try:
                    writer.write(request)
                    assert b"result" not in await reader.readline()
                except ConnectionError:
                    pass

    asyncio.run(scenario())


def test_each_cli_gets_the_methods_its_own_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))

    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _, claude, folder = await _launch(rig, "claude")
            args = cast("list[str]", claude["args"])
            config = _json(args[args.index("--mcp-config") + 1])
            assert str(folder / "aconsole") in json.dumps(config)
            plugin = Path(args[args.index("--plugin-dir") + 1])
            assert (plugin / "skills" / "aconsole-project-state" / "SKILL.md").is_file()
            hooks = cast("dict[str, object]", _json(args[args.index("--settings") + 1])["hooks"])
            assert {"PreToolUse", "PermissionRequest", "UserPromptSubmit"} <= set(hooks)
            assert not (rig.root / ".mcp.json").exists() and not (rig.root / ".claude").exists()

            _, codex, folder = await _launch(rig, "codex")
            text = "\n".join(cast("list[str]", codex["args"]))
            assert f'mcp_servers.aconsole.command="{folder / "aconsole"}"' in text
            assert "hooks.UserPromptSubmit" in text and "hooks.PreToolUse" in text

    asyncio.run(scenario())


def test_prompt_note_comes_once_until_something_changes(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            session = await rig.session("s", str(rig.profile("claude", _CLI).name))
            analysis = rig.space.services.analysis(await rig.resources())
            await analysis.begin_session(session)
            access = ProjectAccess(analysis.read, session, "full")
            agent = rig.approvals.register(rig.project, session, "claude", str(rig.root),
                                           context=access.prompt_context)
            first = await rig.approvals.hook(agent.token, _PROMPT)
            assert "no_checks" in str(first["context"])
            assert len(str(first["context"]).encode()) <= 1024
            assert (await rig.approvals.hook(agent.token, _PROMPT))["context"] == ""
            assert await rig.approvals.hook("foreign", _PROMPT) == {"decision": "none"}
            access.close()

    asyncio.run(scenario())


def test_isolated_cli_reads_through_its_own_mount(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            session = await rig.session("s", rig.profile("claude", _CLI).name)
            analysis = rig.space.services.analysis(await rig.resources())
            await analysis.begin_session(session)
            access = ProjectAccess(analysis.read, session, "commands")
            await access.open()
            runtime = system_runtime(tmp_path / "worker")
            target = ExecutionServices(runtime).agent_target(rig.root, access=access.folder)
            code = "import subprocess; subprocess.run(['aconsole', 'project', 'status'])"
            process = await runtime.launcher().launch(
                target, ("/usr/bin/python3", "-c", code), stdio=ChildStdio(-3, -1, -1),
                deadline=asyncio.get_running_loop().time() + 20)
            out, err = await process.communicate()
            assert session in out.decode() and "no_checks" in out.decode(), err
            access.close()

    asyncio.run(scenario())


def test_hook_script_is_silent_without_the_daemon() -> None:
    script = Path(__file__).resolve().parents[3] / (
        "src/infrastructure/agents/approval_hook_script.py")

    async def scenario() -> None:
        environment = {**os.environ, "ACONSOLE_HOOK_URL": "http://127.0.0.1:1/x",
                       "ACONSOLE_HOOK_TOKEN": "t"}
        process = await asyncio.create_subprocess_exec(
            "/usr/bin/python3", "-I", script, "prompt", "claude", stdin=-1, stdout=-1,
            stderr=-1, env=environment)
        async with asyncio.timeout(5):
            out, _ = await process.communicate(b'{"prompt":"hi"}')
        assert (process.returncode, out) == (0, b"")

    asyncio.run(scenario())


def test_economy_setting_chooses_the_detail_and_every_answer_is_measured(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = (rig.root / "a.py").write_text("def here() -> None: ...\n", encoding="utf-8")
            session, _, folder = await _launch(rig, "claude")
            code, out, _ = await _run(folder, "project", "findings")
            assert code == 0 and _json(out)["detail"] == "full"
            set_context_economy(rig.settings.connection, rig.project, True)
            code, out, _ = await _run(folder, "project", "findings")
            assert code == 0 and _json(out)["detail"] == "compact"
            code, out, _ = await _run(folder, "project", "file-context", "a.py", "--detail", "full")
            assert code == 0 and _json(out)["detail"] == "full"
            resources = await rig.resources()
            rows = await resources.writer.submit(lambda connection: connection.execute(
                """SELECT work_session_id, tool, mode, bytes > 0 FROM context_deliveries
                ORDER BY at_ms, rowid""").fetchall())
            assert rows == [(session, "project_findings", "full", 1),
                            (session, "project_findings", "compact", 1),
                            (session, "project_file_context", "full", 1)]

    asyncio.run(scenario())


async def _ask(folder: Path, method: str, params: dict[str, object]) -> dict[str, object]:
    reader, writer = await asyncio.open_unix_connection(folder / "project.sock")
    writer.write(json.dumps({"method": method, "params": params}).encode() + b"\n")
    await writer.drain()
    line = await reader.readline()
    writer.close()
    return _json(line.decode())


def test_conditional_reads_answer_unchanged_only_when_the_policy_allows(tmp_path: Path) -> None:
    from contracts.cache_policy_dto import CachePolicy, CacheValues
    from infrastructure.persistence.cache_policy_store import save_policy

    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            session, _, folder = await _launch(rig, "claude")
            first = cast("dict[str, object]", (await _ask(folder, "project_status", {}))["result"])
            etag = str(first["etag"])
            assert len(etag) == 24
            # Off by default: the same etag still gets the whole answer.
            again = await _ask(folder, "project_status", {"if_none_match": etag})
            assert "coverage" in cast("dict[str, object]", again["result"])
            _ = save_policy(rig.settings.connection, rig.project, CachePolicy(
                defaults=CacheValues(conditional_reads=True)), 0)
            same = cast("dict[str, object]", (await _ask(
                folder, "project_status", {"if_none_match": etag}))["result"])
            assert (same["unchanged"], same["etag"]) == (True, etag)
            other = await _ask(folder, "project_status", {"if_none_match": "stale"})
            assert "coverage" in cast("dict[str, object]", other["result"])
            resources = await rig.resources()
            rows = await resources.writer.submit(lambda connection: connection.execute(
                """SELECT unchanged FROM context_deliveries WHERE work_session_id = ?
                ORDER BY at_ms, rowid""", (session,)).fetchall())
            assert rows == [(0,), (0,), (1,), (0,)]
            assert resources.cache.stats()["hits"] == 3

    asyncio.run(scenario())
