"""K08: fold provider HTTP responses into the three job outcomes.

The test never opens a socket. A local fake implements the injected
``HttpPort`` and records every request. A 200 body becomes ``complete``; 401,
403, and 429 become ``action_required`` after exactly one call; a temporary
503 or transport timeout is retried only within the fixed budget and the
single deadline. An already-expired deadline performs no call at all.
"""

from __future__ import annotations

import asyncio
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import final, override

import pytest

from application.use_cases.submit_research_dto import RedactedRequest
from domain.enums.domain_enums import JobOutcomeKind, JobStatus
from infrastructure.research.api_research_provider import (
    ApiResearchProvider,
    HttpRequest,
    HttpResponse,
    ProviderOutcome,
    TransportError,
    TransportTimeout,
)

_URL = "http://127.0.0.1:9/research"
_BODY = '{"answer":"The index uses a covering query.","sources":["https://example.test/a"]}'


@dataclass
class _FakeHttp:
    """One local provider transcript; no external client is involved."""

    responses: list[object]
    requests: list[HttpRequest] = field(default_factory=list)

    async def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if not self.responses:
            raise AssertionError("provider called more times than the fixture allows")
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        assert isinstance(response, HttpResponse)
        return response


@dataclass
class _AdvancingClock:
    value: float = 100.0
    step: float = 10.0

    def __call__(self) -> float:
        return self.value


@final
class _AdvancingHttp(_FakeHttp):
    """A 503 that consumes clock time so the shared deadline can expire."""

    def __init__(self, clock: _AdvancingClock) -> None:
        super().__init__([HttpResponse(503), HttpResponse(503)])
        self._clock: _AdvancingClock = clock

    @override
    async def send(self, request: HttpRequest) -> HttpResponse:
        response = await super().send(request)
        self._clock.value += self._clock.step
        return response


def _request() -> RedactedRequest:
    return RedactedRequest(
        fields=("Summarize the index strategy.",),
        mode="perplexity_deep",
        focus="internet",
    )


def _provider(
    http: _FakeHttp,
    *,
    attempts: int = 3,
    clock: Callable[[], float] | None = None,
) -> ApiResearchProvider:
    if clock is None:
        return ApiResearchProvider(http, url=_URL, max_attempts=attempts)
    return ApiResearchProvider(http, url=_URL, max_attempts=attempts, clock=clock)


def _deadline(seconds: float = 30.0) -> float:
    return time.monotonic() + seconds


@pytest.mark.thread_unsafe
def test_200_403_and_timeout_produce_complete_action_and_retryable_failure() -> None:
    asyncio.run(_three_jobs())


@pytest.mark.thread_unsafe
def test_200_403_429_and_timeout_stay_within_the_fixed_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket.socket, "connect", _blocked_connect)
    asyncio.run(_boundary_matrix())


@pytest.mark.thread_unsafe
def test_expired_deadline_and_bad_dto_forbid_extra_calls() -> None:
    asyncio.run(_deadline_and_bad_dto())


@pytest.mark.thread_unsafe
def test_temporary_503_is_retried_only_within_the_budget() -> None:
    asyncio.run(_retry_503())


async def _three_jobs() -> None:
    http = _FakeHttp(
        [
            HttpResponse(200, _BODY),
            HttpResponse(403),
            TransportTimeout("provider did not answer"),
            TransportError("connection reset"),
        ]
    )
    provider = _provider(http, attempts=2)

    complete = await provider.run(_request(), deadline=_deadline())
    action = await provider.run(_request(), deadline=_deadline())
    timeout = await provider.run(_request(), deadline=_deadline())

    assert complete.kind is JobOutcomeKind.COMPLETE
    assert complete.status is JobStatus.SUCCEEDED
    assert complete.job_status is JobStatus.SUCCEEDED
    assert complete.attempts == 1
    assert complete.answer is not None
    assert complete.answer.body == "The index uses a covering query."
    assert complete.answer.sources[0].url == "https://example.test/a"

    assert action.kind is JobOutcomeKind.ACTION_REQUIRED
    assert action.status is JobStatus.FAILED
    assert action.is_action_required is True
    assert action.reason_code == "provider_forbidden"
    assert action.attempts == 1
    assert action.to_job_outcome().is_action_required is True

    assert timeout.kind is JobOutcomeKind.RETRYABLE_FAILURE
    assert timeout.status is JobStatus.FAILED
    assert timeout.retryable is True
    assert timeout.attempts == 2
    assert len(http.requests) == 1 + 1 + 2


async def _boundary_matrix() -> None:
    http = _FakeHttp(
        [
            HttpResponse(200, _BODY),
            HttpResponse(401),
            HttpResponse(403),
            HttpResponse(429),
            TransportTimeout("timeout"),
            TransportTimeout("timeout"),
            TransportTimeout("timeout"),
        ]
    )
    provider = _provider(http, attempts=3)

    complete = await provider.run(_request(), deadline=_deadline())
    unauthorized = await provider.run(_request(), deadline=_deadline())
    forbidden = await provider.run(_request(), deadline=_deadline())
    limited = await provider.run(_request(), deadline=_deadline())
    timed_out = await provider.run(_request(), deadline=_deadline())

    assert complete.kind is JobOutcomeKind.COMPLETE
    assert unauthorized.kind is JobOutcomeKind.ACTION_REQUIRED
    assert unauthorized.reason_code == "provider_unauthorized"
    assert forbidden.kind is JobOutcomeKind.ACTION_REQUIRED
    assert forbidden.reason_code == "provider_forbidden"
    assert limited.kind is JobOutcomeKind.ACTION_REQUIRED
    assert limited.reason_code == "provider_rate_limited"
    assert timed_out.kind is JobOutcomeKind.RETRYABLE_FAILURE
    assert timed_out.reason_code == "provider_timeout"
    assert timed_out.attempts == 3
    assert len(http.requests) == 1 + 1 + 1 + 1 + 3

    assert unauthorized.to_job_outcome().kind is JobOutcomeKind.ACTION_REQUIRED
    assert forbidden.to_job_outcome().kind is JobOutcomeKind.ACTION_REQUIRED
    assert limited.to_job_outcome().kind is JobOutcomeKind.ACTION_REQUIRED
    assert timed_out.to_job_outcome().kind is JobOutcomeKind.RETRYABLE_FAILURE


async def _deadline_and_bad_dto() -> None:
    expired_http = _FakeHttp([HttpResponse(200, _BODY)])
    expired = await _provider(expired_http).run(
        _request(),
        deadline=time.monotonic() - 1.0,
    )
    assert expired.kind is JobOutcomeKind.RETRYABLE_FAILURE
    assert expired.reason_code == "deadline_exceeded"
    assert expired.attempts == 0
    assert expired_http.requests == []

    malformed_http = _FakeHttp([HttpResponse(200, '{"unexpected":true}')])
    malformed = await _provider(malformed_http).run(_request(), deadline=_deadline())
    assert isinstance(malformed, ProviderOutcome)
    assert malformed.kind is JobOutcomeKind.RETRYABLE_FAILURE
    assert malformed.reason_code == "provider_invalid_response"
    assert malformed.attempts == 1
    assert len(malformed_http.requests) == 1

    clock = _AdvancingClock()
    deadline_http = _AdvancingHttp(clock)
    expired_mid_retry = await _provider(
        deadline_http,
        attempts=3,
        clock=clock,
    ).run(_request(), deadline=100.5)
    assert expired_mid_retry.kind is JobOutcomeKind.RETRYABLE_FAILURE
    assert expired_mid_retry.reason_code == "deadline_exceeded"
    assert expired_mid_retry.attempts == 1
    assert len(deadline_http.requests) == 1


async def _retry_503() -> None:
    recovered_http = _FakeHttp([HttpResponse(503), HttpResponse(200, _BODY)])
    recovered = await _provider(recovered_http, attempts=2).run(
        _request(),
        deadline=_deadline(),
    )
    assert recovered.kind is JobOutcomeKind.COMPLETE
    assert recovered.attempts == 2
    assert len(recovered_http.requests) == 2

    exhausted_http = _FakeHttp([HttpResponse(503), HttpResponse(503), HttpResponse(503)])
    exhausted = await _provider(exhausted_http, attempts=3).run(
        _request(),
        deadline=_deadline(),
    )
    assert exhausted.kind is JobOutcomeKind.RETRYABLE_FAILURE
    assert exhausted.reason_code == "provider_http_503"
    assert exhausted.attempts == 3
    assert len(exhausted_http.requests) == 3


def _blocked_connect(_self: socket.socket, address: object) -> None:
    raise AssertionError(f"test reached a real socket connect for {address!r}")
