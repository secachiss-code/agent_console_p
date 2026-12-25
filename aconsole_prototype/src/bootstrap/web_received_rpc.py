"""Commands for files made by a site: into the session, and from it into the project."""

from __future__ import annotations

import asyncio
import mimetypes
import re
import sqlite3
from pathlib import PurePath
from typing import final

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_errors import invalid
from bootstrap.browser_projects import BrowserProjects
from bootstrap.web_queue_rpc import task_of
from contracts import web_work_dto as dto
from infrastructure.persistence import web_file_store as files
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.web.project_files import MAX_FILE
from infrastructure.web.received_file import read_download, save_to_project
from presentation.transport.rpc_router import RpcRouter

_ID = re.compile(r"[\w.-]{8,80}", re.ASCII)


@final
class WebReceivedRpc:
    def __init__(self, projects: BrowserProjects) -> None:
        self._projects = projects

    def register(self, router: RpcRouter) -> None:
        router.register("web.receive", dto.WebReceiveParams, self.receive)
        router.register("web.saveFile", dto.WebSaveFileParams, self.save)

    async def receive(self, principal: Principal, raw: object) -> dto.WebFileView:
        """The same download again, from another page of AConsole, changes nothing."""
        if not isinstance(raw, dto.WebReceiveParams) or not _ID.fullmatch(raw.file_id):
            raise invalid("Неверный файл.")
        resources = await self._open(principal)
        task = task_of(resources, raw.task_id)
        if task.origin_session.startswith("concept:"):
            raise invalid("Файлы принимаются только в Web-сессии.")
        try:
            data = await asyncio.to_thread(read_download, raw.path)
        except FileNotFoundError as error:
            raise invalid("Файла уже нет в загрузках браузера.") from error
        except (OSError, ValueError) as error:
            raise invalid(str(error)) from error
        name = "".join(char for char in PurePath(raw.path).name if char.isprintable())[:120]
        file = dto.WebFileView(file_id=raw.file_id, name=name or "file", size=len(data),
                               mime=mimetypes.guess_type(name)[0] or "application/octet-stream")

        def keep(connection: sqlite3.Connection) -> bool:
            return files.receive(connection, task, raw.question_id, file, data)

        if not await resources.writer.submit(keep):
            raise invalid("Вопроса, к которому относится файл, уже нет.")
        _ = self._projects.entry(principal).workspace.web_notice()
        return file

    async def save(self, principal: Principal, raw: object) -> dto.WebSavedFile:
        if not isinstance(raw, dto.WebSaveFileParams):
            raise invalid("Неверный файл.")
        resources = await self._open(principal)
        with resources.reads.connection() as connection:
            data = files.part(connection, raw.file_id, 0, MAX_FILE)
        if not data:
            raise invalid("Этого файла уже нет в сессии.")
        root = self._projects.entry(principal).root
        try:
            path = await asyncio.to_thread(save_to_project, root, raw.path, data)
        except ValueError as error:
            raise invalid(str(error)) from error
        return dto.WebSavedFile(path=path)

    async def _open(self, principal: Principal) -> ProjectResources:
        space = self._projects.entry(principal).workspace
        return await space.projects.activate(space.project_id, principal)
