"""A real daemon with two projects: what each connection may reach."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from tests.unit.bootstrap.daemon_socket import DaemonSocket, cookie

from bootstrap.app_config import AppConfig
from bootstrap.app_container import AppContainer

pytestmark = pytest.mark.thread_unsafe


def _password(_service: str, _name: str) -> str:
    return "unit-key"


def test_connections_stay_in_their_project_and_generation(tmp_path: Path) -> None:
    async def scenario() -> None:
        (tmp_path / "data").mkdir()
        _ = (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
        for name in ("one", "two"):
            (tmp_path / name).mkdir()
            _ = (tmp_path / name / f"{name}.py").write_text("x = 1\n", encoding="utf-8")
        container = AppContainer.boot()
        runtime = await container.start_e0(AppConfig(
            settings_path=tmp_path / "data" / "settings.db", client_dir=tmp_path,
            read_password=_password, local_agents=True))
        port = runtime.port
        access = await asyncio.to_thread(cookie, port)

        async def connect(project: str, epoch: str = "") -> DaemonSocket:
            socket = await DaemonSocket.connect(port, access, project, epoch)
            assert isinstance(socket, DaemonSocket)
            return socket

        try:
            control = await connect("local")
            opened = [await control.call("workspace.open", root=str(tmp_path / name))
                      for name in ("one", "two")]
            ids = [str(_result(reply)["project_id"]) for reply in opened]
            listed = _rows(await control.call("project.list"))
            rows = {str(row["project_id"]): row for row in listed}
            epochs = [str(rows[ident]["epoch"]) for ident in ids]
            assert [rows[ident]["state"] for ident in ids] == ["open", "open"]
            assert any(note.get("method") == "project.changed" or "project.changed" in str(note)
                       for note in control.notices)

            one, two = await connect(ids[0], epochs[0]), await connect(ids[1], epochs[1])
            assert epochs[0] in str(one.hello) and epochs[1] in str(two.hello)
            assert "error" in await one.call("app.snapshot", project_id=ids[1])
            assert "error" in await one.call("project.list")
            assert "error" in await control.call("analysis.status", session_id="")
            assert "result" in await one.call("project.touch")
            assert await DaemonSocket.connect(port, access, ids[0], epochs[1]) == 403
            assert await DaemonSocket.connect(port, "aconsole=x", ids[0], epochs[0]) == 403

            closed = await control.call("project.close", project_id=ids[0], epoch=epochs[0])
            assert _result(closed)["state"] == "closed"
            assert await one.ended()
            assert "result" in await two.call("project.touch")
            assert await DaemonSocket.connect(port, access, ids[0], epochs[0]) == 403

            _ = await control.call("workspace.open", root=str(tmp_path / "one"))
            fresh = next(str(row["epoch"]) for row in _rows(await control.call("project.list"))
                         if row["project_id"] == ids[0])
            assert fresh != epochs[0]
            assert await DaemonSocket.connect(port, access, ids[0], epochs[0]) == 403
            assert "error" in await control.call(
                "project.close", project_id=ids[0], epoch=epochs[0])
            again = await connect(ids[0], fresh)
            snapshot = _result(await again.call("app.snapshot", project_id=ids[0]))
            assert snapshot["epoch"] == fresh
            for socket in (control, two, again):
                socket.close()
        finally:
            await container.aclose()

    asyncio.run(scenario())


def _result(reply: dict[str, object]) -> dict[str, object]:
    result = reply.get("result")
    assert isinstance(result, dict), reply
    return result  # pyright: ignore[reportUnknownVariableType]


def _rows(reply: dict[str, object]) -> list[dict[str, object]]:
    result = reply.get("result")
    assert isinstance(result, list), reply
    return result  # pyright: ignore[reportUnknownVariableType]
