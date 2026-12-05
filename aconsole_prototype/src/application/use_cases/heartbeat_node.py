"""Renew one live node lease through the project unit of work.

``HeartbeatNode`` is the application boundary for H04. It checks the
authenticated project, the current owner tab, and the request values before any
writer call, then reads the lease time from the injected clock contract. The
scoped unit of work reloads the node inside the same writer transaction that
extends the expiry and compares the stored owner, boot id, fence, and expiry
against that reading. An expired lease, a stale fence, or a different owner is
refused without writing, so a late heartbeat never revives a lease.
"""

from __future__ import annotations

import time
from typing import final

from application.use_cases.claim_node import LeaseReceipt, Principal
from application.use_cases.heartbeat_node_protocol import Clock, HeartbeatNodeUnitOfWork
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


class _SystemClock:
    """Default lease clock on the persisted epoch-second scale."""

    def monotonic(self) -> float:
        return time.time()


@final
class HeartbeatNode:
    """Validate one heartbeat, then let the scoped writer extend the lease."""

    def __init__(
        self,
        uow: HeartbeatNodeUnitOfWork,
        clock: Clock | None = None,
    ) -> None:
        self._uow: HeartbeatNodeUnitOfWork = uow
        self._clock: Clock = _SystemClock() if clock is None else clock

    async def heartbeat(
        self,
        principal: Principal,
        node_id: str,
        fence: int,
    ) -> LeaseReceipt:
        """Extend only the live lease of ``principal`` for ``node_id``."""
        safe_node_id = _required_id(node_id, "node_id")
        safe_fence = _required_version(fence, "fence")
        _authorize_project(principal, self._uow.project_id)
        tab_id = _required_tab(principal)
        boot_id = _optional_boot(principal)
        return await self._uow.compare_and_set_heartbeat(
            safe_node_id,
            safe_fence,
            tab_id,
            boot_id,
            self._clock.monotonic(),
        )

    async def execute(
        self,
        principal: Principal,
        node_id: str,
        fence: int,
    ) -> LeaseReceipt:
        """Compatibility entry point for command bindings that spell it execute."""
        return await self.heartbeat(principal, node_id, fence)


def _required_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid(f"{field} must be a non-empty string", check=field)
    return value


def _required_version(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _invalid(f"{field} must be a non-negative integer", check=field)
    return value


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot heartbeat a node in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _required_tab(principal: Principal) -> str:
    raw: object = getattr(principal, "tab_id", None)
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise _invalid("principal.tab_id must be a non-empty string", check="tab")
    return raw


def _optional_boot(principal: Principal) -> str | None:
    raw: object = getattr(principal, "boot_id", None)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise _invalid("principal.boot_id must be text", check="boot_id")
    if not raw:
        return None
    if "\x00" in raw:
        raise _invalid("principal.boot_id must not contain NUL", check="boot_id")
    return raw


def _invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "Clock",
    "HeartbeatNode",
    "HeartbeatNodeUnitOfWork",
    "LeaseReceipt",
    "Principal",
]
