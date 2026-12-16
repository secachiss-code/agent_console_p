"""Commands that change the document of a concept: save, restore and delete.

A save names the revision the editor opened; a restore the head the person saw.
Either is refused with ``CONCEPT_REVISION_CONFLICT`` when the concept moved on.
"""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable
from typing import final

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_errors import invalid
from contracts import concept_dto as dto
from infrastructure.persistence import concept_work_store as concepts
from infrastructure.persistence.project_db_registry import ProjectResources
from presentation.transport.rpc_router import RpcRouter

_MAX_TEXT = 200_000
type Open = Callable[[Principal], Awaitable[ProjectResources]]
type State = Callable[[Principal, dto.ConceptReadParams], Awaitable[dto.ConceptState]]


@final
class ConceptDocRpc:
    def __init__(self, open_project: Open, state: State) -> None:
        self._open = open_project
        self._state = state

    def register(self, router: RpcRouter) -> None:
        router.register("concept.save", dto.ConceptSaveParams, self.save)
        router.register("concept.restore", dto.ConceptRestoreParams, self.restore)
        router.register("concept.delete", dto.ConceptRefParams, self.delete)

    async def save(self, principal: Principal, raw: object) -> dto.ConceptState:
        """The revision the editor opened must still be the current one."""
        if not isinstance(raw, dto.ConceptSaveParams):
            raise invalid("Неверная концепция.")
        title, text = " ".join(raw.title.split())[:200], raw.markdown.strip()
        if not title or not text or len(text) > _MAX_TEXT or "\0" in text:
            raise invalid("Нужны название и текст концепции до 200 000 знаков.")
        slug = raw.slug or f"concept_{secrets.token_hex(8)}"
        resources = await self._open(principal)
        _ = await resources.writer.submit(lambda connection: concepts.save_concept(
            connection, principal.project_id, slug, raw.revision if raw.slug else 0, title,
            text, "Правка человека" if raw.slug else "Начало", "human"))
        return await self._state(principal, dto.ConceptReadParams(slug=slug))

    async def restore(self, principal: Principal, raw: object) -> dto.ConceptState:
        if not isinstance(raw, dto.ConceptRestoreParams):
            raise invalid("Неверная ревизия.")
        resources = await self._open(principal)
        try:
            _ = await resources.writer.submit(lambda connection: concepts.restore(
                connection, principal.project_id, raw.slug, raw.revision, raw.head))
        except ValueError as error:
            raise invalid(str(error)) from None
        return await self._state(principal, dto.ConceptReadParams(slug=raw.slug))

    async def delete(self, principal: Principal, raw: object) -> dto.ConceptState:
        if not isinstance(raw, dto.ConceptRefParams):
            raise invalid("Неверная концепция.")
        resources = await self._open(principal)
        await resources.writer.submit(
            lambda connection: concepts.delete_concept(connection, principal.project_id, raw.slug))
        return await self._state(principal, dto.ConceptReadParams())
