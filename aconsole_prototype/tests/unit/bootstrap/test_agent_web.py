"""An agent asks a web model through the page and the companion, under the person's rules."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import final

import pytest
from tests.unit.bootstrap.web_rig import answer, claim, event, send, web_rpc
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from bootstrap.agent_web import AgentWeb
from contracts import web_dto as dto
from contracts import web_queue_dto as queue_dto
from contracts import web_tool_dto as tool
from core.errors.aconsole_error import AconsoleError

pytestmark = pytest.mark.thread_unsafe


@final
class _Pages:
    def __init__(self) -> None:
        self.open = 0
        self.told = 0

    def notify(self) -> int:
        self.told += 1
        return self.open


async def _state(web: AgentWeb, dialog: str, question: str = "") -> tool.WebDialogState:
    result = await web.call(None, tool.WebWaitQuery(dialog=dialog, question=question, seconds=1))
    assert isinstance(result, tool.WebDialogState)
    return result


def test_agent_question_goes_to_the_page_and_the_answer_comes_back(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            rpc, who = await web_rpc(rig, tmp_path)
            resources = await rig.space.projects.activate(rig.project, who)
            pages = _Pages()
            web = AgentWeb(rig.project, "s1", resources, rig.settings, None, pages.notify)
            ask = tool.WebAskQuery(site="perplexity", text="Последняя версия SQLite?")

            sites = await web.call(None, tool.WebSitesQuery())
            assert isinstance(sites, tool.WebSites) and sites.approval == "session"
            assert not next(item for item in sites.sites if item.site == "perplexity").usable
            with pytest.raises(AconsoleError, match="has not allowed"):
                _ = await web.call(None, ask)
            _ = await rpc.configure(who, dto.WebConfigureParams(
                provider_id="perplexity", auto=True))
            # Under the session rule the question needs a person, and this agent has none.
            with pytest.raises(AconsoleError, match="cannot ask the person"):
                _ = await web.call(None, ask)
            state = await rpc.configure(who, dto.WebConfigureParams(agents="free"))
            assert state.agents == "free"

            asked = await web.call(None, tool.WebAskQuery(
                site="perplexity", text="Последняя версия SQLite?", request_id="r-1"))
            assert isinstance(asked, tool.WebDialogState)
            assert asked.state == "waiting_page" and "No AConsole page" in asked.note
            assert asked.delivery_state == "queued" and asked.question
            again = await web.call(None, tool.WebAskQuery(
                site="perplexity", text="Последняя версия SQLite?", request_id="r-1"))
            assert isinstance(again, tool.WebDialogState)
            assert (again.dialog, again.question) == (asked.dialog, asked.question)
            dialog = asked.dialog
            job = await claim(rpc, who)
            assert job is not None and (job.task_id, job.provider_id, job.send) == (
                dialog, "perplexity", True)
            assert await claim(rpc, who, "ext2") is None
            # Preparing and the click are not "on the site" yet.
            preparing = await _state(web, dialog)
            assert (preparing.state, preparing.delivery_state) == ("waiting_page", "preparing")
            assert (await event(rpc, who, job, "begin_send")).granted
            assert (await _state(web, dialog)).delivery_state == "submitting"
            assert (await event(rpc, who, job, "sent")).state == "sent"
            assert (await _state(web, dialog)).state == "on_site"
            _ = await answer(rpc, who, job, "3.51", "r1")
            answered = await _state(web, dialog, asked.question)
            assert (answered.state, answered.answer) == ("answered", "3.51")

            pages.open = 1
            more = await web.call(None, tool.WebAskQuery(dialog=dialog, text="А дата выхода?"))
            assert isinstance(more, tool.WebDialogState)
            assert more.state == "waiting_page" and "No AConsole page" not in more.note
            # A wait by the dialog alone is fixed on its last question at the call.
            assert (await _state(web, dialog)).question == more.question
            assert (await _state(web, dialog, asked.question)).answer == "3.51"
            read = await web.call(None, tool.WebReadQuery(dialog=dialog))
            assert isinstance(read, tool.WebDialog)
            assert [item.role for item in read.messages] == ["question", "answer", "question"]

            other = AgentWeb(rig.project, "s2", resources, rig.settings, None, pages.notify)
            listed = await other.call(None, tool.WebDialogsQuery())
            assert isinstance(listed, tool.WebDialogs) and listed.dialogs == ()
            with pytest.raises(AconsoleError, match="No such dialog"):
                _ = await other.call(None, tool.WebDeleteQuery(dialog=dialog))
            _ = await web.call(None, tool.WebDeleteQuery(dialog=dialog))
            assert (await rpc.list(who, None)).tasks == ()

    asyncio.run(scenario())


def test_session_rule_asks_the_person_once(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _, who = await web_rpc(rig, tmp_path)
            resources = await rig.space.projects.activate(rig.project, who)
            pages = _Pages()
            agent = rig.approvals.register(rig.project, "s7", "claude", str(rig.root))
            web = AgentWeb(rig.project, "s7", resources, rig.settings, rig.approvals,
                           pages.notify)
            ask = tool.WebAskQuery(site="gemini", text="Что такое WAL?")

            first = await web.call(agent, ask)
            assert isinstance(first, tool.WebDialogState) and first.state == "approval"
            await asyncio.sleep(0)
            card = next(iter(rig.approvals.queue.cards.values()))
            assert card.request.detail.startswith("Gemini: Что такое WAL?")
            assert rig.approvals.queue.settle(card, ("allow", ""), "person")
            for _ in range(50):
                if (await _state(web, first.dialog)).state != "approval":
                    break
            assert (await _state(web, first.dialog)).state == "waiting_page"
            assert pages.told == 1
            assert first.question

            second = await web.call(agent, ask)
            assert isinstance(second, tool.WebDialogState) and second.state == "waiting_page"
            assert rig.approvals.queue.cards == {}

            stranger = rig.approvals.register(rig.project, "s8", "claude", str(rig.root))
            other = AgentWeb(rig.project, "s8", resources, rig.settings, rig.approvals,
                             pages.notify)
            refused = await other.call(stranger, ask)
            assert isinstance(refused, tool.WebDialogState)
            await asyncio.sleep(0)
            card = next(iter(rig.approvals.queue.cards.values()))
            assert rig.approvals.queue.settle(card, ("deny", "no"), "person")
            assert (await _state(other, refused.dialog)).state == "refused"

    asyncio.run(scenario())


def test_an_approval_belongs_to_its_question_and_to_its_run(tmp_path: Path) -> None:
    """W04: a late decision about Q1 never lets Q2 go; the end of the run withdraws it."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            rpc, who = await web_rpc(rig, tmp_path)
            resources = await rig.space.projects.activate(rig.project, who)
            pages = _Pages()
            agent = rig.approvals.register(rig.project, "s9", "claude", str(rig.root))
            web = AgentWeb(rig.project, "s9", resources, rig.settings, rig.approvals,
                           pages.notify)
            first = await web.call(agent, tool.WebAskQuery(site="gemini", text="Q1"))
            assert isinstance(first, tool.WebDialogState) and first.state == "approval"
            await asyncio.sleep(0)
            card = next(iter(rig.approvals.queue.cards.values()))
            _ = await rpc.queue.resolve(who, queue_dto.WebResolveParams(
                task_id=first.dialog, question_id=first.question, action="cancel"))
            second = await web.call(agent, tool.WebAskQuery(dialog=first.dialog, text="Q2"))
            assert isinstance(second, tool.WebDialogState) and second.state == "approval"
            assert rig.approvals.queue.settle(card, ("allow", ""), "person")
            for _ in range(20):
                await asyncio.sleep(0)
            assert (await _state(web, first.dialog, first.question)).delivery_state \
                == "cancelled"
            assert (await _state(web, first.dialog, second.question)).delivery_state \
                == "approval"
            assert await claim(rpc, who) is None

            # The run that was allowed ends: its queued question waits for a person again.
            third = await web.call(agent, tool.WebAskQuery(site="gemini", text="Q3"))
            assert isinstance(third, tool.WebDialogState) and third.state == "waiting_page"
            rig.approvals.forget(agent)
            assert await claim(rpc, who) is None
            back = await _state(web, third.dialog, third.question)
            assert (back.delivery_state, back.reason) == ("approval", "run_ended")
            _ = await rpc.queue.resolve(who, queue_dto.WebResolveParams(
                task_id=third.dialog, question_id=third.question, action="approve_recovery"))
            job = await claim(rpc, who)
            assert job is not None and job.question_id == third.question
            await send(rpc, who, job)

    asyncio.run(scenario())


def test_switching_to_approvals_holds_questions_queued_without_one(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            rpc, who = await web_rpc(rig, tmp_path)
            resources = await rig.space.projects.activate(rig.project, who)
            web = AgentWeb(rig.project, "s1", resources, rig.settings, None, _Pages().notify)
            _ = await rpc.configure(who, dto.WebConfigureParams(agents="free"))
            asked = await web.call(None, tool.WebAskQuery(site="gemini", text="Что нового?"))
            assert isinstance(asked, tool.WebDialogState)
            _ = await rpc.configure(who, dto.WebConfigureParams(agents="session"))
            held = await _state(web, asked.dialog)
            assert (held.state, held.reason) == ("approval", "policy_changed")
            assert await claim(rpc, who) is None

    asyncio.run(scenario())
