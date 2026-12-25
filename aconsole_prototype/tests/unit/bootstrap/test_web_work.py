"""Web models of a Web session: the shared memory, tools, files, skills and estimated tokens."""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path

import pytest
from tests.unit.bootstrap.web_rig import answer, claim, head, send, web_rpc
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.use_cases.read_app_snapshot import Principal
from application.use_cases.token_estimate import estimate_tokens
from bootstrap.browser_web_rpc import WebRpc
from contracts import web_dto as dto
from contracts import web_queue_dto as queue_dto
from contracts import web_work_dto as work_dto
from contracts.web_session import WEB_PROFILE, WEB_TITLE
from core.errors.aconsole_error import AconsoleError

pytestmark = pytest.mark.thread_unsafe
PHOTO = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 1000


def _ask(text: str, session: str, site: str = "gemini", **other: str) -> dto.WebAskParams:
    return dto.WebAskParams(text=text, provider_id=site, mode_id="chat", session_id=session,
                            continues=other.get("continues", ""), task_id=other.get("task"),
                            skill_id=other.get("skill", ""))


async def _allow(web: WebRpc, who: Principal, *sites: str) -> None:
    for site in sites:
        _ = await web.configure(who, dto.WebConfigureParams(provider_id=site, auto=True))


async def _turn(web: WebRpc, who: Principal, text: str, reply: str) -> queue_dto.WebJob:
    """The extension sends the next question and brings ``text`` back with the dialog's link."""
    job = await claim(web, who)
    assert job is not None and job.send
    await send(web, who, job)
    _ = await web.queue.import_answer(who, dto.WebImportParams(
        task_id=job.task_id, question_id=job.question_id, attempt_id=job.attempt_id, text=text,
        reply_id=reply, session_url=f"{job.url.rstrip('/')}/{job.task_id}"
        if not job.resumed else job.url))
    return job


async def _contents(web: WebRpc, who: Principal, job: queue_dto.WebJob, file: str) -> bytes:
    data, last = b"", False
    while not last:
        part = await web.files.file(who, work_dto.WebFileParams(
            task_id=job.task_id, question_id=job.question_id, attempt_id=job.attempt_id,
            file_id=file, offset=len(data)))
        data, last = data + base64.b64decode(part.data), part.last
    return data


def test_a_site_taken_up_again_gets_only_what_it_missed(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            web, who = await web_rpc(rig, tmp_path)
            await _allow(web, who, "kimi")
            session = await rig.session(WEB_TITLE, WEB_PROFILE)
            state = await web.ask(who, _ask("Цель", session, skill="tech-overview"))
            first = state.selected
            assert first is not None
            job = await _turn(web, who, "Ответ А", "a1")
            assert "# Обзор технологии" in job.prompt and "# Инструменты AConsole" in job.prompt
            assert job.prompt.endswith("Цель")

            moved = (await web.ask(who, _ask("Второе", session, "kimi", continues=first))).selected
            assert moved is not None and moved != first
            job = await _turn(web, who, "Ответ Б", "b1")
            # The skill belongs to the session: the new site gets it too.
            for part in ("# Обзор технологии", "# Инструменты AConsole", "Цель", "Ответ А"):
                assert part in job.prompt

            state = await web.ask(who, _ask("Третье", session, continues=moved))
            assert state.selected == first and len(state.tasks) == 2
            assert [item.text for item in state.earlier] == ["Второе", "Ответ Б"]
            job = await _turn(web, who, "Ответ В", "a2")
            assert job.resumed and "Ответ Б" in job.prompt and job.prompt.endswith("Третье")
            for part in ("Ответ А", "Цель", "# Обзор технологии", "# Инструменты AConsole"):
                assert part not in job.prompt

            _ = await web.ask(who, _ask("Четвёртое", session, task=first))
            assert (await _turn(web, who, "Ответ Г", "a3")).prompt == "Четвёртое"
            sent = (await web.read(who, dto.WebTaskParams(task_id=first))).questions
            assert sent[0].sent is not None and sent[0].sent.skills > 0 and sent[0].sent.tools > 0
            assert sent[1].sent is not None and sent[1].sent.history > 0
            assert sent[2].sent == work_dto.WebSent(question=estimate_tokens("Четвёртое"))

            usage = await web.files.usage(who, work_dto.WebUsageParams(from_ms=0, to_ms=2**60))
            rows = {row.provider_id: row for row in usage.rows}
            assert (rows["gemini"].questions, rows["kimi"].questions) == (3, 1)
            assert rows["gemini"].last_5h == 3 and rows["gemini"].context > rows["gemini"].sent
            nothing = await web.files.usage(who, work_dto.WebUsageParams(
                from_ms=0, to_ms=2**60, session_id="other"))
            assert nothing.rows == ()

    asyncio.run(scenario())


def test_a_model_reads_texts_and_gets_a_photo_as_a_file(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            web, who = await web_rpc(rig, tmp_path)
            session = await rig.session(WEB_TITLE, WEB_PROFILE)
            _ = (rig.root / "app.py").write_text("print('да')\npassword = 'hunter2'\n")
            _ = (rig.root / "photo.png").write_bytes(PHOTO)
            _ = (rig.root / ".env").write_text("KEY=1")
            (rig.root / "link.txt").symlink_to("/etc/hostname")
            task = (await web.ask(who, _ask("Что в файлах?", session))).selected
            assert task is not None
            _ = await _turn(web, who, "Читаю.\n\n```aconsole\n"
                            + '{"tool": "file_read", "path": "app.py"}\n```\n\n```json\n'
                            + '{"tool": "file_read", "path": "photo.png"}\n```\n\n'
                            + '{"tool": "file_read", "path": ".env"}\n'
                            + '{"tool": "file_read", "path": "../../etc/passwd"}\n'
                            + '{"tool": "file_read", "path": "link.txt"}\n'
                            + '{"tool": "project_tree"}\n\n'
                            + '```python\n{"tool": "project_status"}\n```', "a1")
            job = await claim(web, who)
            assert job is not None and job.send and job.resumed
            assert "1: print('да')" in job.prompt and "hunter2" not in job.prompt
            assert "photo.png приложен" in job.prompt and "KEY=1" not in job.prompt
            assert job.prompt.count("— ошибка") == 3 and "project_status" not in job.prompt
            assert [(file.name, file.mime, file.size) for file in job.files] == [
                ("photo.png", "image/png", len(PHOTO))]
            assert await _contents(web, who, job, job.files[0].file_id) == PHOTO
            with pytest.raises(AconsoleError, match="не относится"):
                _ = await web.files.file(who, work_dto.WebFileParams(
                    task_id=job.task_id, question_id=job.question_id, attempt_id="other",
                    file_id=job.files[0].file_id, offset=0))
            await send(web, who, job)
            state = await answer(web, who, job, "Готово", "a2")
            assert [call.state for call in state.calls] == ["done", "done", *["failed"] * 3, "done"]
            assert state.calls[1].file == "photo.png" and head(state, task).head_state == ""
            # Nothing is asked again, and the next question goes alone.
            assert await claim(web, who) is None

    asyncio.run(scenario())


def test_files_of_a_person_follow_the_conversation(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            web, who = await web_rpc(rig, tmp_path)
            await _allow(web, who, "kimi")
            session = await rig.session(WEB_TITLE, WEB_PROFILE)

            async def part(offset: int, data: bytes) -> work_dto.WebAttached:
                return await web.files.attach(who, work_dto.WebAttachParams(
                    session_id=session, upload_id="u1", name="../dir/photo.png", mime="image/png",
                    size=len(PHOTO), offset=offset, data=base64.b64encode(data).decode()))

            assert (await part(0, PHOTO[:100_000])).file is None
            file = (await part(100_000, PHOTO[100_000:])).file
            assert file is not None and file.name == "photo.png"
            with pytest.raises(AconsoleError, match="прервалась"):
                _ = await part(5, b"x")
            asked = _ask("Что на фото?", session)
            first = (await web.ask(who, dto.WebAskParams(
                text=asked.text, provider_id="gemini", mode_id="chat", session_id=session,
                files=(file.file_id,)))).selected
            assert first is not None
            job = await _turn(web, who, "Кот", "a1")
            assert [item.file_id for item in job.files] == [file.file_id]
            state = await web.ask(who, _ask("Точно?", session, "kimi", continues=first))
            assert state.earlier[0].files == (file,) and state.messages[0].files == ()
            job = await _turn(web, who, "Да", "b1")
            assert [item.file_id for item in job.files] == [
                file.file_id]
            with pytest.raises(AconsoleError, match="файлы ещё раз"):
                _ = await web.ask(who, dto.WebAskParams(text="Ещё", task_id=first,
                                                        files=("gone",)))

    asyncio.run(scenario())


def test_tools_stop_after_some_turns_and_can_be_switched_off(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            web, who = await web_rpc(rig, tmp_path)
            session = await rig.session(WEB_TITLE, WEB_PROFILE)
            folder = rig.root / ".aconsole" / "skills" / "house-style"
            folder.mkdir(parents=True)
            _ = (folder / "SKILL.md").write_text(
                "---\nname: house-style\ndescription: Стиль\n---\n\n# Стиль\n\nПиши коротко.\n")
            broken = folder.parent / "broken"
            broken.mkdir()
            _ = (broken / "SKILL.md").write_text("нет заголовка")
            state = await web.ask(who, _ask("Начни", session))
            task = state.selected
            assert task is not None and "`house-style` — Стиль" in head(state, task).prompt
            assert {item.id for item in state.skills} == {"tech-overview", "house-style"}
            call = '```aconsole\n{"tool": "skill_read", "name": "house-style"}\n```'
            for number in range(7):
                job = await _turn(web, who, call, f"a{number}")
                assert number == 0 or "Пиши коротко." in job.prompt
            assert await claim(web, who) is None
            _ = await web.ask(who, _ask("Хватит", session, task=task))
            job = await _turn(web, who, "Ок", "b")
            assert "Пиши коротко." in job.prompt and job.prompt.endswith("Хватит")

            options = await web.files.options(who, work_dto.WebOptionsParams(
                session_id=session, tools=False, skills=("house-style",)))
            assert options == work_dto.WebOptions(tools=False, skills=("house-style",))
            _ = await web.ask(who, _ask("Дальше", session, task=task))
            job = await _turn(web, who, call, "c")
            assert job.prompt.startswith("# Стиль") and job.prompt.endswith("Дальше")
            assert await claim(web, who) is None

    asyncio.run(scenario())
