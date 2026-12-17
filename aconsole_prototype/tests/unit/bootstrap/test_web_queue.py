"""The queue of a web dialog under races, repeats and withdrawn settings (W01–W07, W13)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from tests.unit.bootstrap.web_rig import answer, claim, event, head, send, web_rpc
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.use_cases.read_app_snapshot import Principal
from application.use_cases.web_delivery_rules import SUBMIT_MS
from contracts import web_dto as dto
from contracts import web_queue_dto as queue_dto
from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence import web_attempt_store, web_sql

pytestmark = pytest.mark.thread_unsafe


def _ask(text: str, task: str | None = None, request: str = "") -> dto.WebAskParams:
    return dto.WebAskParams(task_id=task, text=text, provider_id="gemini", mode_id="chat",
                            request_id=request)


def _reason(error: pytest.ExceptionInfo[AconsoleError]) -> object:
    return error.value.details.get("reason")


def test_two_windows_claim_one_head_and_a_repeat_returns_the_same_question(
        tmp_path: Path) -> None:
    """W01, W13."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            rpc, who = await web_rpc(rig, tmp_path)
            first = await rpc.ask(who, _ask("Какая база?", request="req-1"))
            again = await rpc.ask(who, _ask("Какая база?", request="req-1"))
            assert (again.selected, again.receipt) == (first.selected, first.receipt)
            assert len(again.tasks) == 1
            with pytest.raises(AconsoleError) as error:
                _ = await rpc.ask(who, _ask("Другая база?", request="req-1"))
            assert _reason(error) == "request_conflict"
            task = first.selected
            assert task is not None
            _ = await rpc.ask(who, _ask("И ещё?", task))

            jobs = await asyncio.gather(*(claim(rpc, who, f"ext{index}") for index in range(4)))
            taken = [job for job in jobs if job is not None]
            assert len(taken) == 1 and taken[0].question_id == first.receipt
            state = await rpc.read(who, dto.WebTaskParams(task_id=task))
            assert (head(state, task).head_state, head(state, task).waiting) == ("preparing", 1)

    asyncio.run(scenario())


def test_a_repeated_answer_keeps_the_next_question_queued(tmp_path: Path) -> None:
    """W02, W03."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            rpc, who = await web_rpc(rig, tmp_path)
            task = (await rpc.ask(who, _ask("Q1"))).selected
            assert task is not None
            job = await claim(rpc, who)
            assert job is not None
            await send(rpc, who, job)
            saved = await answer(rpc, who, job, "A1", "reply-1")
            q2 = (await rpc.ask(who, _ask("Q2", task))).receipt
            repeated = await answer(rpc, who, job, "A1", "reply-1")
            assert repeated.receipt == saved.receipt == "reply-1"
            assert head(repeated, task).head_question == q2
            assert head(repeated, task).head_state == "queued"
            assert [item.text for item in repeated.messages if item.role == "answer"] == ["A1"]
            with pytest.raises(AconsoleError) as error:
                _ = await answer(rpc, who, job, "A1 другой", "reply-1")
            assert _reason(error) == "reply_conflict"
            with pytest.raises(AconsoleError) as error:
                _ = await answer(rpc, who, job, "Второй ответ", "reply-2")
            assert _reason(error) == "answer_conflict"
            # A person may keep a late answer in the history of its question.
            kept = await rpc.queue.import_answer(who, dto.WebImportParams(
                task_id=task, question_id=job.question_id, text="Поздний", history_only=True))
            assert head(kept, task).head_question == q2
            assert [item.question_id for item in kept.messages if item.role == "answer"] == [
                job.question_id, job.question_id]

    asyncio.run(scenario())


def test_a_click_is_granted_once_and_never_after_auto_is_withdrawn(tmp_path: Path) -> None:
    """W05, W07."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            rpc, who = await web_rpc(rig, tmp_path)
            task = (await rpc.ask(who, _ask("Q1"))).selected
            assert task is not None
            job = await claim(rpc, who)
            assert job is not None and job.send
            _ = await rpc.configure(who, dto.WebConfigureParams(provider_id="gemini", auto=False))
            refused = await event(rpc, who, job, "begin_send")
            assert not refused.granted and refused.state == "needs_user"
            _ = await rpc.configure(who, dto.WebConfigureParams(provider_id="gemini", auto=True))
            # Turning auto on again does not prepare it by itself.
            assert await claim(rpc, who) is None
            state = await rpc.queue.resolve(who, queue_dto.WebResolveParams(
                task_id=task, question_id=job.question_id, action="resume_preparation"))
            assert head(state, task).head_state == "queued"
            job = await claim(rpc, who)
            assert job is not None
            first, *repeats = await asyncio.gather(*(
                event(rpc, who, job, "begin_send") for _ in range(3)))
            granted = [item for item in (first, *repeats) if item.granted]
            assert len(granted) == 1 and granted[0].window_ms == 5000
            assert {item.reason for item in (first, *repeats) if not item.granted} == {
                "already_granted"}
            # The grant was given: nothing prepares the question again.
            with pytest.raises(AconsoleError):
                _ = await rpc.queue.resolve(who, queue_dto.WebResolveParams(
                    task_id=task, question_id=job.question_id, action="resume_preparation"))
            assert (await event(rpc, who, job, "uncertain")).state == "uncertain"
            assert await claim(rpc, who) is None

    asyncio.run(scenario())


def test_a_closed_tab_before_and_after_the_grant(tmp_path: Path) -> None:
    """W06 on the daemon side, and the decisions of a person about an uncertain question."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            rpc, who = await web_rpc(rig, tmp_path)
            task = (await rpc.ask(who, _ask("Q1"))).selected
            assert task is not None
            job = await claim(rpc, who)
            assert job is not None
            # Before the grant the attempt may simply be prepared again.
            assert (await event(rpc, who, job, "needs_user")).state == "needs_user"
            _ = await rpc.queue.resolve(who, queue_dto.WebResolveParams(
                task_id=task, question_id=job.question_id, action="resume_preparation"))
            stale, job = job, await claim(rpc, who)
            assert job is not None and job.attempt_id != stale.attempt_id
            assert not (await event(rpc, who, stale, "begin_send")).granted
            assert (await event(rpc, who, job, "begin_send")).granted
            assert (await event(rpc, who, job, "uncertain")).state == "uncertain"
            q2 = (await rpc.ask(who, _ask("Q2", task))).receipt
            assert await claim(rpc, who) is None
            decide = queue_dto.WebResolveParams(task_id=task, question_id=job.question_id,
                                          action="confirm_not_sent")
            state = await rpc.queue.resolve(who, decide)
            assert head(state, task).head_state == "needs_user"
            assert head(await rpc.queue.resolve(who, decide), task).head_state == "needs_user"
            sent = await rpc.queue.resolve(who, queue_dto.WebResolveParams(
                task_id=task, question_id=job.question_id, action="confirm_sent"))
            assert head(sent, task).head_state == "sent"
            closed = await rpc.queue.resolve(who, queue_dto.WebResolveParams(
                task_id=task, question_id=job.question_id, action="close_dialog"))
            assert head(closed, task).closed and head(closed, task).head_state == ""
            assert {(item.question_id, item.state) for item in closed.questions} == {
                (job.question_id, "cancelled"), (q2, "cancelled")}
            with pytest.raises(AconsoleError) as error:
                _ = await rpc.ask(who, _ask("Q3", task))
            assert _reason(error) == "dialog_closed"

    asyncio.run(scenario())


def test_an_outdated_extension_gets_no_work_and_a_manual_answer_works(tmp_path: Path) -> None:
    """R01 for the protocol, W12 for a person without the extension."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            rpc, who = await web_rpc(rig, tmp_path)
            state = await rpc.ask(who, _ask("Q1"))
            task = state.selected
            assert task is not None
            old = await rpc.queue.claim(who, queue_dto.WebClaimParams(protocol=1, instance="old"))
            assert isinstance(old, queue_dto.WebClaim) and old.job is None
            assert old.reason == "protocol_outdated"
            manual = await rpc.queue.resolve(who, queue_dto.WebResolveParams(
                task_id=task, question_id=state.receipt, action="send_manually"))
            assert head(manual, task).head_state == "needs_user"
            assert await claim(rpc, who) is None
            done = await rpc.queue.import_answer(who, dto.WebImportParams(
                task_id=task, text="Ответ вручную"))
            assert head(done, task).head_state == ""
            assert done.messages[-1].question_id == state.receipt

    asyncio.run(scenario())


def test_a_click_that_ran_out_is_announced_by_the_next_claim(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """D4: the browser that clicked is gone; the next claim tells the pages it is uncertain."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            rpc, who = await web_rpc(rig, tmp_path)
            task = (await rpc.ask(who, _ask("Ушёл ли?"))).selected
            assert task is not None
            job = await claim(rpc, who, "old-browser")
            assert job is not None
            assert (await event(rpc, who, job, "begin_send")).granted
            told: list[str] = []

            def notice(principal: Principal) -> None:
                told.append(principal.project_id)

            monkeypatch.setattr(rpc.queue, "_notice", notice)
            later = web_sql.now_ms() + SUBMIT_MS + 1
            monkeypatch.setattr(web_attempt_store, "now_ms", lambda: later)
            assert await claim(rpc, who, "new-browser") is None
            assert told == [rig.project]
            state = await rpc.read(who, dto.WebTaskParams(task_id=task))
            assert head(state, task).head_state == "uncertain"

    asyncio.run(scenario())
