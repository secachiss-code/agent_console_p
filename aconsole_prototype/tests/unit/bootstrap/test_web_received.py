"""Files that a site made: from the downloads into the session and from it into the project."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from tests.unit.bootstrap.web_rig import web_rpc
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from contracts import web_dto as dto
from contracts import web_work_dto as work
from contracts.web_session import WEB_PROFILE, WEB_TITLE
from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence import web_file_store as files
from infrastructure.web.received_file import read_download, save_to_project

pytestmark = pytest.mark.thread_unsafe


def test_a_download_joins_its_question_once_and_goes_to_the_project_on_request(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            web, who = await web_rpc(rig, tmp_path)
            session = await rig.session(WEB_TITLE, WEB_PROFILE)
            state = await web.ask(who, dto.WebAskParams(
                text="Сделай отчёт", provider_id="gemini", mode_id="chat", session_id=session))
            assert state.selected is not None
            saved = tmp_path / "Отчёт (1).pdf"
            _ = saved.write_bytes(b"%PDF\x00\xff")
            asked = work.WebReceiveParams(file_id="download-1", task_id=state.selected,
                                          question_id=state.questions[0].question_id,
                                          path=str(saved))
            _ = await web.received.receive(who, asked)
            file = await web.received.receive(who, asked)
            assert (file.name, file.mime, file.size) == ("Отчёт (1).pdf", "application/pdf", 6)
            resources = await web.queue._open(who)  # pyright: ignore[reportPrivateUsage]
            with resources.reads.connection() as connection:
                assert files.received(connection, asked.task_id, asked.question_id) == (file,)

            to = work.WebSaveFileParams(file_id=file.file_id, path="docs/new/a.pdf")
            assert (await web.received.save(who, to)).path == "docs/new/a.pdf"
            root = web.received._projects.entry(who).root  # pyright: ignore[reportPrivateUsage]
            assert (root / "docs/new/a.pdf").read_bytes() == b"%PDF\x00\xff"
            with pytest.raises(AconsoleError, match="уже есть"):
                _ = await web.received.save(who, to)

    asyncio.run(scenario())


def test_only_ordinary_files_come_in_and_only_new_ones_are_written(tmp_path: Path) -> None:
    root, away = tmp_path / "project", tmp_path / "away"
    root.mkdir()
    away.mkdir()
    (root / "link").symlink_to(away)
    for path in ("../a", "/a", "", "docs/", ".git/hooks/x", ".env", "a/../../b", "link/a"):
        with pytest.raises(ValueError, match="."):
            _ = save_to_project(root, path, b"x")
    assert not list(away.iterdir())

    secret = away / ".env"
    _ = secret.write_text("KEY=1", encoding="utf-8")
    (away / "alias").symlink_to(secret)
    (away / "empty").touch()
    os.mkfifo(away / "pipe")
    for name in (".env", "alias", "empty", "pipe"):
        with pytest.raises((ValueError, OSError)):
            _ = read_download(str(away / name))
