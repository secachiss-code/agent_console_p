"""Validation, gates, and safe diagnostics for the E2 feature lifecycle."""

from __future__ import annotations

import asyncio
import logging
import threading
import weakref

from bootstrap.feature_lifecycle_dto import FeatureHandle
from bootstrap.feature_lifecycle_enums import FeatureName
from bootstrap.feature_lifecycle_protocol import FeatureFactory
from bootstrap.feature_registry import FeatureRegistry
from bootstrap.ingest_dto import SafeError
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import SessionStatus

_LOG = logging.getLogger(__name__)
type _Key = tuple[str, FeatureName]


class Gates:
    """One asyncio lock per ``(session, feature)``, per running thread loop."""

    def __init__(self) -> None:
        self._guard: threading.Lock = threading.Lock()
        self._by_loop: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[_Key, asyncio.Lock]
        ] = weakref.WeakKeyDictionary()

    def __getitem__(self, key: _Key) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        with self._guard:
            gates = self._by_loop.get(loop)
            if gates is None:
                gates = {}
                self._by_loop[loop] = gates
            gate = gates.get(key)
            if gate is None:
                gate = asyncio.Lock()
                gates[key] = gate
            return gate


async def discard_factory(factory: FeatureFactory, session_id: str) -> None:
    """Best-effort rollback; the original start failure remains authoritative."""
    try:
        await factory.stop(session_id)
    except BaseException as error:
        _LOG.warning("E2 cleanup failed for %s: %s", session_id, type(error).__name__)


def published_handle(value: object, session_id: str, feature: FeatureName) -> FeatureHandle:
    if not isinstance(value, FeatureHandle):
        return FeatureHandle(session_id, feature, value)
    if value.session_id != session_id or value.feature != feature:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"Factory returned a handle for another session or feature: {feature.value}",
            details={"check": "feature_handle", "feature": feature.value},
        )
    return value


def confirmed_session(session: object) -> str:
    session_id = confirmed_session_id(getattr(session, "session_id", None))
    status = getattr(session, "status", None)
    if isinstance(status, SessionStatus) and status is not SessionStatus.ACTIVE:
        raise AconsoleError(
            code=ErrorCode.NODE_TRANSITION_INVALID,
            category=ErrorCategory.DOMAIN,
            message=f"Cannot activate E2 for session '{session_id}' in state {status.value}",
            details={"check": "session_status", "session_id": session_id},
        )
    return session_id


def confirmed_session_id(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="session_id must be a non-empty string",
            details={"check": "session"},
        )
    return value


def confirmed_feature(value: object) -> FeatureName:
    if isinstance(value, FeatureName):
        return value
    if isinstance(value, str):
        try:
            return FeatureName(value.strip().casefold())
        except ValueError:
            pass
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"Unknown E2 feature: {value!r}",
        details={"check": "feature"},
    )


def feature_order(feature: FeatureName) -> str:
    return feature.value


def unsupported_feature(feature: FeatureName) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.SECURITY,
        message=f"E2 feature '{feature.value}' is not available",
        hint="Supply a factory for the selected capability",
        details={"check": "feature", "feature": feature.value},
    )


def publish_unavailable(
    registry: FeatureRegistry,
    feature: FeatureName,
    action: str,
    error: BaseException,
) -> None:
    _ = registry.mark_unavailable(
        feature.value,
        SafeError(
            f"{feature.value}_{action}_failed",
            f"E2 feature '{feature.value}' failed to {action}",
            {"type": type(error).__name__},
        ),
    )


__all__: list[str] = []
