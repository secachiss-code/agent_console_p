"""An agent asks a web model through the page and the companion, under the person's rules."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import final

import pytest
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.use_cases.read_app_snapshot import Principal
from bootstrap.agent_web import AgentWeb
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_web_rpc import WebRpc
from contracts import web_dto as dto
from contracts import web_tool_dto as tool
from core.errors.aconsole_error import AconsoleError
from infrastructure.web.companion_folder import CompanionFolder

pytestmark = pytest.mark.thread_unsafe


@final
class _Browser:
    def obstacle(self) -> str:
        return ""

    async def open(self, url: str) -> None:
        raise AssertionError(f"no site is opened by the daemon here: {url}")


@final
class _Pages:
    def __init__(self) -> None:
        self.open = 0
        self.told = 0

    def notify(self) -> int:
        self.told += 1
        return self.open


async def _rpc(rig: WorkspaceRig, tmp_path: Path) -> tuple[WebRpc, Principal]:
    config = AppConfig(settings_path=tmp_path / "data" / "settings.db")
    projects = BrowserProjects(config, rig.settings, BrowserAccess("local"),
                               lambda _project, _root, _epoch: rig.space)
    entry = await projects.open(rig.root)
    rpc = WebRpc(projects, rig.settings, _Browser(), lambda: "", CompanionFolder(None))
    return rpc, Principal(rig.project, "local", epoch=entry.epoch)


async def _state(web: AgentWeb, dialog: str) -> tool.WebDialogState:
    result = await web.call(None, tool.WebWaitQuery(dialog=dialog, seconds=1))
    assert isinstance(result, tool.WebDialogState)
    return result


def test_agent_question_goes_to_the_page_and_the_answer_comes_back(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            rpc, who = await _rpc(rig, tmp_path)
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

            asked = await web.call(None, ask)
            assert isinstance(asked, tool.WebDialogState)
            assert asked.state == "waiting_page" and "No AConsole page" in asked.note
            dialog = asked.dialog
            pending = await rpc.pending(who, None)
            assert [(job.task_id, job.provider_id, job.send) for job in pending.jobs] == [
                (dialog, "perplexity", True)]
            assert pending.tasks[0].origin_session == "s1"

            _ = await rpc.open(who, dto.WebOpenParams(task_id=dialog, companion=True))
            assert (await rpc.pending(who, None)).jobs == ()
            assert (await _state(web, dialog)).state == "on_site"
            _ = await rpc.import_answer(who, dto.WebImportParams(
                task_id=dialog, text="3.51", reply_id="r1"))
            answered = await _state(web, dialog)
            assert (answered.state, answered.answer) == ("answered", "3.51")

            pages.open = 1
            more = await web.call(None, tool.WebAskQuery(dialog=dialog, text="А дата выхода?"))
            assert isinstance(more, tool.WebDialogState)
            assert more.state == "waiting_page" and "No AConsole page" not in more.note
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
            _, who = await _rpc(rig, tmp_path)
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
