"""T03: refuse a loopback client before the handler, or pass project A through."""

from __future__ import annotations

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.transport.loopback_guard import LoopbackGuard
from presentation.transport.loopback_protocol import ConfirmedProject
from presentation.transport.wire_fixture import (
    FOREIGN_ORIGIN,
    LOOPBACK_ORIGINS,
    PROJECT_A,
    PROJECT_B,
    TOKEN_A,
    admitted_project_request,
    foreign_origin_request,
    foreign_project_request,
    loopback_request,
)


class _Spy:
    def __init__(self) -> None:
        self.projects: list[str] = []

    def __call__(self, confirmed: ConfirmedProject) -> str:
        self.projects.append(confirmed.project_id)
        return "admitted"


def test_foreign_origin_is_refused_before_the_handler() -> None:
    request = foreign_origin_request()
    spy = _Spy()
    body = request.resource.body

    with pytest.raises(AconsoleError) as caught:
        _ = LoopbackGuard(LOOPBACK_ORIGINS).invoke(
            request.transport,
            request.session,
            request.command,
            spy,
        )

    assert caught.value.code == ErrorCode.INGEST_ORIGIN_FORBIDDEN
    assert caught.value.category == ErrorCategory.SECURITY
    assert caught.value.details["check"] == "origin"
    assert FOREIGN_ORIGIN in caught.value.message
    _assert_token_hidden(caught.value)
    assert spy.projects == []
    assert request.resource.reads == 0
    assert request.resource.writes == 0
    assert request.resource.body == body


def test_foreign_project_is_refused_without_touching_the_resource() -> None:
    request = foreign_project_request()
    spy = _Spy()
    body = request.resource.body

    with pytest.raises(AconsoleError) as caught:
        _ = LoopbackGuard(LOOPBACK_ORIGINS).invoke(
            request.transport,
            request.session,
            request.command,
            spy,
        )

    assert caught.value.code == ErrorCode.INGEST_UNAUTHORIZED
    assert caught.value.category == ErrorCategory.SECURITY
    assert caught.value.details["check"] == "ownership"
    assert PROJECT_B in caught.value.message
    assert PROJECT_A in caught.value.message
    _assert_token_hidden(caught.value)
    assert spy.projects == []
    assert request.resource.reads == 0
    assert request.resource.writes == 0
    assert request.resource.body == body


def test_owned_project_reaches_the_handler_with_confirmed_context() -> None:
    request = admitted_project_request()
    spy = _Spy()
    body = request.resource.body

    admitted = LoopbackGuard(LOOPBACK_ORIGINS).invoke(
        request.transport,
        request.session,
        request.command,
        spy,
    )

    assert admitted == "admitted"
    assert spy.projects == [PROJECT_A]
    assert request.resource.reads == 0
    assert request.resource.writes == 0
    assert request.resource.body == body


def test_origin_is_rejected_before_token_and_project_checks() -> None:
    request = loopback_request(
        origin=FOREIGN_ORIGIN,
        session_project=PROJECT_A,
        claimed_project=PROJECT_B,
        presented_token="other-token",
    )
    spy = _Spy()

    with pytest.raises(AconsoleError) as caught:
        _ = LoopbackGuard(LOOPBACK_ORIGINS).invoke(
            request.transport,
            request.session,
            request.command,
            spy,
        )

    assert caught.value.code == ErrorCode.INGEST_ORIGIN_FORBIDDEN
    assert caught.value.details["check"] == "origin"
    assert spy.projects == []
    assert request.resource.reads == 0


def test_lookalike_origin_and_unconfirmed_token_do_not_call_the_handler() -> None:
    guard = LoopbackGuard(LOOPBACK_ORIGINS)
    lookalike = loopback_request(
        origin="http://127.0.0.1.example",
        session_project=PROJECT_A,
        claimed_project=PROJECT_A,
    )
    mismatch = loopback_request(
        origin="http://localhost",
        session_project=PROJECT_A,
        claimed_project=PROJECT_A,
        presented_token="other-token",
    )
    spy = _Spy()

    with pytest.raises(AconsoleError) as caught:
        _ = guard.invoke(lookalike.transport, lookalike.session, lookalike.command, spy)
    assert caught.value.code == ErrorCode.INGEST_ORIGIN_FORBIDDEN

    with pytest.raises(AconsoleError) as caught:
        _ = guard.invoke(mismatch.transport, mismatch.session, mismatch.command, spy)
    assert caught.value.code == ErrorCode.INGEST_UNAUTHORIZED
    assert caught.value.details["check"] == "session"
    _assert_token_hidden(caught.value)
    assert spy.projects == []

    localhost = loopback_request(
        origin="http://localhost",
        session_project=PROJECT_A,
        claimed_project=PROJECT_A,
    )
    admitted = guard.invoke(localhost.transport, localhost.session, localhost.command, spy)
    assert admitted == "admitted"
    assert spy.projects == [PROJECT_A]


def _assert_token_hidden(error: AconsoleError) -> None:
    rendered = " ".join(
        (
            str(error),
            error.message,
            error.hint or "",
            " ".join(str(item) for item in error.details.values()),
        )
    )
    assert TOKEN_A not in rendered
    assert "other-token" not in rendered
