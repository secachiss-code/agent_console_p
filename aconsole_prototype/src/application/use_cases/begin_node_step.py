"""Open the current L2 step under one live lease (H20).

``BeginNodeStep`` is the application boundary of ``step_begin``. It validates
the caller and request values first, then asks the project unit of work for one
consistent snapshot: the current attempt, its derived D20 cursor, the live
lease, and the scoped node fields. A missing attempt, a foreign node, a stale
fence, an expired lease, or another tab/boot is refused before any context is
assembled.

The snapshot is shaped by I13. Its key is the canonical digest of
``(attempt, cursor, fence)``. A repeat before a successful submit returns the
same key, cursor, and context; after submit the cursor moves and the next begin
opens the following step. No attempt is created here, so a completed step is
never reopened.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import final

from application.context.step_context_shaper import StepContextShaper
from application.use_cases.begin_node_step_dto import OpenStep, StepContext
from application.use_cases.begin_node_step_payload import open_step_digest
from application.use_cases.begin_node_step_protocol import (
    BeginNodeStepUnitOfWork,
    Principal,
    StepContextSource,
)
from application.use_cases.begin_node_step_source import SnapshotContextSource
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


@final
class BeginNodeStep:
    """Validate one begin request, then shape the verified open step."""

    def __init__(
        self,
        uow: BeginNodeStepUnitOfWork,
        *,
        source: StepContextSource | None = None,
        shaper: StepContextShaper | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._uow: BeginNodeStepUnitOfWork = uow
        self._source: StepContextSource = SnapshotContextSource() if source is None else source
        self._shaper: StepContextShaper = StepContextShaper() if shaper is None else shaper
        self._clock: Callable[[], float] = time.time if clock is None else clock
        self._open: tuple[str, StepContext] | None = None

    async def begin(
        self,
        principal: Principal,
        node_id: str,
        attempt_id: str,
        fence: int,
    ) -> StepContext:
        """Return the current cursor and its I13 context, or a typed refusal."""
        safe_node = _required_id(node_id, "node_id")
        safe_attempt = _required_id(attempt_id, "attempt_id")
        safe_fence = _validated_fence(fence)
        _authorize_project(principal, self._uow.project_id)
        tab_id, boot_id = _lease_owner(principal)
        step = await self._uow.open_step(
            safe_node,
            safe_attempt,
            safe_fence,
            tab_id,
            boot_id,
            self._clock(),
        )
        key = open_step_digest(step.attempt_id, step.cursor, step.lease.fence)
        cached = self._open
        if cached is not None and cached[0] == key:
            return cached[1]
        result = await self._shape(step, key)
        self._open = (key, result)
        return result

    async def execute(
        self,
        principal: Principal,
        node_id: str,
        attempt_id: str,
        fence: int,
    ) -> StepContext:
        """Alias used by command bindings that expose one ``execute`` method."""
        return await self.begin(principal, node_id, attempt_id, fence)

    async def _shape(self, step: OpenStep, key: str) -> StepContext:
        inputs = await self._source.inputs_for(step)
        shaped = self._shaper.shape(inputs)
        return StepContext(
            node_id=step.node_id,
            attempt_id=step.attempt_id,
            lease_id=step.lease.lease_id,
            fence=step.lease.fence,
            revision=step.revision,
            cursor=step.cursor,
            next_seq=step.next_seq,
            open_step_key=key,
            context=shaped,
        )


def _required_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid(f"{field} must be a non-empty string", check=field)
    return value


def _validated_fence(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _invalid("fence must be a non-negative integer", check="fence")
    return value


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot open a step in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _lease_owner(principal: Principal) -> tuple[str, str | None]:
    raw_tab: object = getattr(principal, "tab_id", None)
    if not isinstance(raw_tab, str) or not raw_tab or "\x00" in raw_tab:
        raise _invalid("principal.tab_id must be a non-empty string", check="tab")
    raw_boot: object = getattr(principal, "boot_id", None)
    if raw_boot is None:
        return raw_tab, None
    if not isinstance(raw_boot, str):
        raise _invalid("principal.boot_id must be text", check="boot_id")
    if not raw_boot:
        return raw_tab, None
    if "\x00" in raw_boot:
        raise _invalid("principal.boot_id must not contain NUL", check="boot_id")
    return raw_tab, raw_boot


def _invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


async def begin(
    principal: Principal,
    node_id: str,
    attempt_id: str,
    fence: int,
    *,
    uow: BeginNodeStepUnitOfWork,
    source: StepContextSource | None = None,
    shaper: StepContextShaper | None = None,
    clock: Callable[[], float] | None = None,
) -> StepContext:
    """Module-level form of :meth:`BeginNodeStep.begin`."""
    return await BeginNodeStep(uow, source=source, shaper=shaper, clock=clock).begin(
        principal,
        node_id,
        attempt_id,
        fence,
    )


__all__ = [
    "BeginNodeStep",
    "BeginNodeStepUnitOfWork",
    "OpenStep",
    "Principal",
    "StepContext",
    "StepContextSource",
    "begin",
    "open_step_digest",
]
