"""The Web commands of one project on a real workspace, and a page with the extension."""

from __future__ import annotations

from pathlib import Path
from typing import final

from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_web_rpc import WebRpc
from contracts import web_dto as dto
from contracts import web_queue_dto as queue_dto
from infrastructure.web.companion_folder import CompanionFolder


@final
class FakeBrowser:
    def __init__(self) -> None:
        self.opened: list[str] = []

    def obstacle(self) -> str:
        return ""

    async def open(self, url: str) -> None:
        self.opened.append(url)


async def web_rpc(
    rig: WorkspaceRig, tmp_path: Path, browser: FakeBrowser | None = None,
) -> tuple[WebRpc, Principal]:
    config = AppConfig(settings_path=tmp_path / "data" / "settings.db")
    projects = BrowserProjects(config, rig.settings, BrowserAccess("local"),
                               lambda _project, _root, _epoch: rig.space)
    entry = await projects.open(rig.root)
    rpc = WebRpc(projects, rig.settings, browser or FakeBrowser(), lambda: "http://127.0.0.1:1",
                 CompanionFolder(None))
    return rpc, Principal(rig.project, "local", epoch=entry.epoch)


async def claim(rpc: WebRpc, who: Principal, instance: str = "ext1") -> queue_dto.WebJob | None:
    found = await rpc.queue.claim(who, queue_dto.WebClaimParams(
        protocol=queue_dto.WEB_PROTOCOL, instance=instance))
    assert isinstance(found, queue_dto.WebClaim)
    return found.job


async def event(
    rpc: WebRpc, who: Principal, job: queue_dto.WebJob, name: str,
) -> queue_dto.WebDelivery:
    result = await rpc.queue.delivery(who, queue_dto.WebDeliveryParams(
        task_id=job.task_id, question_id=job.question_id, attempt_id=job.attempt_id, event=name))
    assert isinstance(result, queue_dto.WebDelivery)
    return result


async def send(rpc: WebRpc, who: Principal, job: queue_dto.WebJob) -> None:
    """The extension clicks once and sees the question on the site."""
    assert (await event(rpc, who, job, "begin_send")).granted
    assert (await event(rpc, who, job, "sent")).state == "sent"


async def answer(
    rpc: WebRpc, who: Principal, job: queue_dto.WebJob, text: str, reply: str,
) -> dto.WebState:
    return await rpc.queue.import_answer(who, dto.WebImportParams(
        task_id=job.task_id, question_id=job.question_id, attempt_id=job.attempt_id,
        text=text, reply_id=reply))


def head(state: dto.WebState, task_id: str) -> dto.WebTaskView:
    return next(item for item in state.tasks if item.task_id == task_id)
