"""Claim one ready L1 node through the project unit of work.

``ClaimNode`` is the application boundary for H03. It checks the authenticated
project, the tab that becomes the lease owner, and the request values before
any writer call. The scoped unit of work runs the readiness, path-scope, version
and live-lease checks inside the same writer transaction that commits the
claim, then :meth:`PlanNode.claim` advances the monotonic fence and stores the
owner, boot id, expiry and attempt counter. A second client that started from
the same node version therefore changes zero rows and receives a typed version
conflict, while a repeated call with the same lease id returns the committed
receipt unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, final

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import NodeStatus


class Principal(Protocol):
    """The authenticated caller, already narrowed to one project and tab."""

    @property
    def project_id(self) -> str:
        """The project this caller may mutate."""
        ...

    @property
    def tab_id(self) -> str:
        """The tab that becomes the lease owner."""
        ...

    @property
    def boot_id(self) -> str | None:
        """The daemon boot that owns the lease, when the caller reports it."""
        ...


class ClaimNodeUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def compare_and_set_claim(
        self,
        node_id: str,
        expected_version: int,
        lease_id: str,
        tab_id: str,
        boot_id: str | None = None,
    ) -> LeaseReceipt:
        """Recheck, claim, and persist one node in a single writer transaction."""
        ...


@dataclass(frozen=True, slots=True)
class LeaseReceipt:
    """The committed lease of one claimed L1 node."""

    node_id: str
    plan_id: str
    node_key: str
    lease_id: str
    fence: int
    tab_id: str
    boot_id: str | None
    expires_at: float
    attempts_used: int
    status: NodeStatus
    version: int

    @property
    def owner_tab_id(self) -> str:
        """Alias used by callers that report the lease owner."""
        return self.tab_id

    @property
    def lease_tab_id(self) -> str:
        """Alias matching the stored plan-node column."""
        return self.tab_id

    @property
    def lease_expires_at(self) -> float:
        """Alias matching the stored plan-node field."""
        return self.expires_at

    @property
    def expires_at_epoch_ms(self) -> int:
        """The stored expiry in the unit used by the database column."""
        return int(round(self.expires_at * 1000.0))

    @property
    def attempt_no(self) -> int:
        """The attempt counter advanced by this claim."""
        return self.attempts_used


@final
class ClaimNode:
    """Validate one claim request, then let the scoped writer commit it."""

    def __init__(self, uow: ClaimNodeUnitOfWork) -> None:
        self._uow: ClaimNodeUnitOfWork = uow

    async def claim(
        self,
        principal: Principal,
        node_id: str,
        expected_version: int,
        lease_id: str,
    ) -> LeaseReceipt:
        """Claim ``node_id`` for the principal tab and return the lease."""
        safe_node_id = _required_id(node_id, "node_id")
        safe_version = _required_version(expected_version, "expected_version")
        safe_lease_id = _required_id(lease_id, "lease_id")
        _authorize_project(principal, self._uow.project_id)
        tab_id = _required_tab(principal)
        boot_id = _optional_boot(principal)
        return await self._uow.compare_and_set_claim(
            safe_node_id,
            safe_version,
            safe_lease_id,
            tab_id,
            boot_id,
        )

    async def execute(
        self,
        principal: Principal,
        node_id: str,
        expected_version: int,
        lease_id: str,
    ) -> LeaseReceipt:
        """Compatibility entry point for command bindings that spell it execute."""
        return await self.claim(principal, node_id, expected_version, lease_id)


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
            message=f"principal cannot claim a node in project {project_id}",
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
    "ClaimNode",
    "ClaimNodeUnitOfWork",
    "LeaseReceipt",
    "Principal",
]
