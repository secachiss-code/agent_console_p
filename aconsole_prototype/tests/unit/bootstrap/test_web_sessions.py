"""Web dialogs as work sessions: creation, the title, the archive, deletion and old dialogs."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
from tests.unit.bootstrap.web_rig import claim, event, web_rpc
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from contracts import web_dto as dto
from contracts.browser_command_dto import SessionRefParams
from contracts.snapshot_dto import SessionSnapshot
from contracts.web_session import WEB_PROFILE, WEB_TITLE
from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence.local_workspace import list_sessions

pytestmark = pytest.mark.thread_unsafe


def _ask(text: str, **other: str) -> dto.WebAskParams:
    return dto.WebAskParams(text=text, provider_id=other.get("site", "gemini"), mode_id="chat",
                            session_id=other.get("session", ""), task_id=other.get("task"),
                            continues=other.get("continues", ""))


async def _sessions(rig: WorkspaceRig) -> dict[str, SessionSnapshot]:
    resources = await rig.resources()
    return {row.session_id: row for row in list_sessions(resources.reads, rig.project)}


async def _write(rig: WorkspaceRig, *queries: str) -> None:
    def change(connection: sqlite3.Connection) -> None:
        for query in queries:
            connection.execute(query).close()

    await (await rig.resources()).writer.submit(change)


def test_a_web_session_lives_like_any_other(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            web, who = await web_rpc(rig, tmp_path)
            session = await rig.session(WEB_TITLE, WEB_PROFILE)
            assert (await _sessions(rig))[session].web
            with pytest.raises(AconsoleError, match="belongs to Web"):
                await rig.start(session)

            state = await web.ask(who, _ask("Какая  база?", session=session))
            task = state.selected
            assert task is not None and state.tasks[0].session_id == session
            assert (await _sessions(rig))[session].title == "Какая база?"
            # The conversation moves to another site inside the same session, the title stays.
            _ = await web.queue.import_answer(who, dto.WebImportParams(task_id=task, text="Любая"))
            state = await web.ask(who, _ask("Точно?", session=session, continues=task))
            assert {item.session_id for item in state.tasks} == {session} and len(state.tasks) == 2
            assert (await _sessions(rig))[session].title == "Какая база?"

            _ = await rig.space.sessions.archive(who, SessionRefParams(session_id=session))
            for wrong in (_ask("Ещё?", task=task), _ask("Ещё?", session=session)):
                with pytest.raises(AconsoleError, match="в архиве"):
                    _ = await web.ask(who, wrong)
            _ = await rig.space.sessions.restore(who, SessionRefParams(session_id=session))

            job = await claim(web, who)
            assert job is not None and (await event(web, who, job, "begin_send")).granted
            with pytest.raises(AconsoleError, match="ушёл ли последний вопрос"):
                _ = await rig.space.sessions.delete(who, SessionRefParams(session_id=session))
            assert session in await _sessions(rig)
            _ = await event(web, who, job, "sent")
            _ = await rig.space.sessions.delete(who, SessionRefParams(session_id=session))
            assert await _sessions(rig) == {} and (await web.list(who, None)).tasks == ()

    asyncio.run(scenario())


def test_dialogs_without_a_session_get_one_once(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            web, who = await web_rpc(rig, tmp_path)
            # A page of the previous version names no session.
            first = (await web.ask(who, _ask("Первый"))).selected
            assert first is not None
            _ = await web.queue.import_answer(who, dto.WebImportParams(task_id=first, text="Да"))
            moved = (await web.ask(who, _ask("Дальше", continues=first))).selected
            branch = (await web.ask(who, _ask("В сторону", continues=first, site="kimi"))).selected
            old = (await web.ask(who, _ask("Старый"))).selected
            assert moved is not None and branch is not None and old is not None
            _ = await web.queue.import_answer(who, dto.WebImportParams(task_id=old, text="Да"))
            # As revision 0026 leaves it, with a dialog of long ago and one of a concept.
            await _write(rig, "DELETE FROM work_sessions", "UPDATE web_tasks SET session_id = ''",
                         f"UPDATE web_tasks SET updated_at_epoch_ms = 5 WHERE task_id = '{old}'")
            await _write(rig, """INSERT INTO web_tasks (task_id, provider_id, mode_id, title, goal,
                prompt, updated_at_epoch_ms, origin_session)
                VALUES ('web_c', 'gemini', 'chat', 'c', '', '', 1, 'concept:x')""")
            for _ in range(2):
                await rig.space.sessions.adopt_web(await rig.resources(), rig.root)
            place = {item.task_id: item.session_id for item in (await web.list(who, None)).tasks}
            assert place["web_c"] == ""
            assert place[first] == place[moved] != place[branch]
            # The branch keeps what was said before it, and nothing goes on in both.
            said = (await web.read(who, dto.WebTaskParams(task_id=branch))).earlier
            assert [item.text for item in said] == ["Первый", "Да"]
            said = (await web.read(who, dto.WebTaskParams(task_id=first))).earlier
            assert [item.text for item in said] == ["Дальше"]
            found = await _sessions(rig)
            assert set(found) == {place[first], place[branch], place[old]}
            assert all(item.web for item in found.values())
            assert found[place[first]].title == "Первый"
            assert found[place[first]].status == "active"
            assert found[place[old]].status == "archived"

    asyncio.run(scenario())
