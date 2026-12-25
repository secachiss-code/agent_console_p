"""Commands for what a web model works with: files, tools, skills and estimated tokens."""

from __future__ import annotations

import base64
import binascii
import re
from collections import OrderedDict
from pathlib import PurePosixPath
from typing import final

from msgspec import structs

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_errors import invalid
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_sessions import require_session
from bootstrap.web_work import WebWork
from contracts import web_work_dto as dto
from core.tools.id_generator import IdGenerator
from infrastructure.persistence import web_attempt_store as attempts
from infrastructure.persistence import web_file_store as files
from infrastructure.persistence import web_usage_store as usage
from infrastructure.persistence import web_work_store as store
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.web.project_files import MAX_FILE
from infrastructure.web.web_skills import save_skill
from presentation.transport.rpc_router import RpcRouter

PART = 120_000
"""Bytes of one part: its base64 stays below the 256 KiB of a WebSocket message."""
_UPLOADS = 8
_ID = re.compile(r"[\w.-]{1,80}", re.ASCII)
_MIME = re.compile(r"[\w.+-]{1,60}/[\w.+-]{1,100}", re.ASCII)


@final
class WebWorkRpc:
    def __init__(self, projects: BrowserProjects, work: WebWork) -> None:
        self._projects = projects
        self._work = work
        self._uploads: OrderedDict[tuple[str, str], bytearray] = OrderedDict()

    def register(self, router: RpcRouter) -> None:
        router.register("web.options", dto.WebOptionsParams, self.options)
        router.register("web.attach", dto.WebAttachParams, self.attach)
        router.register("web.file", dto.WebFileParams, self.file)
        router.register("web.saveSkill", dto.WebSkillParams, self.save_skill)
        router.register("web.usage", dto.WebUsageParams, self.usage)

    async def options(self, principal: Principal, raw: object) -> dto.WebOptions:
        if not isinstance(raw, dto.WebOptionsParams):
            raise invalid("Неверная настройка.")
        resources = await self._open(principal)
        _ = require_session(resources, raw.session_id)
        with resources.reads.connection() as connection:
            now = store.options(connection, raw.session_id)
        if raw.tools is None and raw.skills is None:
            return now
        if raw.skills is not None and not set(raw.skills) <= set(self._work.skills(principal)):
            raise invalid("Такого скилла нет.")
        value = structs.replace(now, tools=now.tools if raw.tools is None else raw.tools,
                                skills=now.skills if raw.skills is None else raw.skills)
        await resources.writer.submit(
            lambda connection: store.save_options(connection, raw.session_id, value))
        return value

    async def attach(self, principal: Principal, raw: object) -> dto.WebAttached:
        """Parts come in order; the file is kept when the last one is here."""
        if not isinstance(raw, dto.WebAttachParams) or not _ID.fullmatch(raw.upload_id):
            raise invalid("Неверный файл.")
        if not 0 < raw.size <= MAX_FILE:
            raise invalid("Файл пустой или больше 10 МБ.")
        try:
            data = base64.b64decode(raw.data, validate=True)
        except binascii.Error as error:
            raise invalid("Файл повреждён при передаче.") from error
        key = (principal.project_id, raw.upload_id)
        if raw.offset == 0:
            self._uploads[key] = bytearray()
            while len(self._uploads) > _UPLOADS:
                _ = self._uploads.popitem(last=False)
        held = self._uploads.get(key)
        if held is None or len(held) != raw.offset or not data \
                or len(held) + len(data) > raw.size:
            _ = self._uploads.pop(key, None)
            raise invalid("Передача файла прервалась: добавьте его ещё раз.")
        held += data
        if len(held) < raw.size:
            return dto.WebAttached(received=len(held))
        del self._uploads[key]
        resources = await self._open(principal)
        _ = require_session(resources, raw.session_id)
        name = "".join(char for char in PurePosixPath(raw.name.replace("\\", "/")).name
                       if char.isprintable())[:120] or "file"
        file = dto.WebFileView(
            file_id=IdGenerator.web_task_id(), name=name, size=raw.size,
            mime=raw.mime if _MIME.fullmatch(raw.mime) else "application/octet-stream")
        content = bytes(held)
        await resources.writer.submit(
            lambda connection: files.add(connection, raw.session_id, file, content))
        return dto.WebAttached(received=raw.size, file=file)

    async def file(self, principal: Principal, raw: object) -> dto.WebFilePart:
        """Only the attempt that holds a question may take the files of this question."""
        if not isinstance(raw, dto.WebFileParams) or raw.offset < 0:
            raise invalid("Неверный файл.")
        resources = await self._open(principal)
        with resources.reads.connection() as connection:
            held = attempts.current(connection, raw.task_id, raw.question_id, raw.attempt_id)
            file = next((item for item in files.attached(connection, raw.task_id, raw.question_id)
                         if item.file_id == raw.file_id), None)
            if held is None or file is None:
                raise invalid("Этот файл не относится к вопросу.")
            data = files.part(connection, raw.file_id, raw.offset, PART)
        return dto.WebFilePart(data=base64.b64encode(data).decode(),
                               last=raw.offset + len(data) >= file.size)

    async def save_skill(self, _principal: Principal, raw: object) -> None:
        if not isinstance(raw, dto.WebSkillParams) or self._work.folder is None:
            raise invalid("Скиллы здесь не сохраняются.")
        try:
            _ = save_skill(self._work.folder, raw.title, raw.description, raw.text)
        except ValueError as error:
            raise invalid(str(error)) from error

    async def usage(self, principal: Principal, raw: object) -> dto.WebUsage:
        if not isinstance(raw, dto.WebUsageParams):
            raise invalid("Неверный период.")
        resources = await self._open(principal)
        while await resources.writer.submit(usage.fill):
            pass
        with resources.reads.connection() as connection:
            return dto.WebUsage(rows=usage.read(
                connection, self._work.sites, raw.from_ms, raw.to_ms, raw.session_id))

    async def _open(self, principal: Principal) -> ProjectResources:
        space = self._projects.entry(principal).workspace
        return await space.projects.activate(space.project_id, principal)
