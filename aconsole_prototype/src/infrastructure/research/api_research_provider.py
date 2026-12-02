"""Map one provider HTTP exchange to the job outcome vocabulary.

K08 owns the provider boundary only. A 2xx body is decoded and validated as a
``ResearchAnswer``; 401, 403, and 429 become ``action_required`` immediately so
a missing permission is never retried; only a temporary transport failure or a
5xx response is retried. Every attempt is bounded by the configured budget and
by the caller's single absolute ``deadline``. A deadline that has already
expired forbids any HTTP call.

The adapter imports no network client. ``HttpPort`` is injected, which keeps CI
on the local fake and lets the job table stay the only status owner.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Mapping
from time import monotonic
from typing import final

from application.use_cases.submit_research_dto import RedactedRequest
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.research.api_research_provider_dto import (
    ProviderOutcome,
)
from infrastructure.research.api_research_provider_http_dto import (
    HttpRequest,
    HttpResponse,
    TransportError,
    TransportTimeout,
)
from infrastructure.research.api_research_provider_protocol import HttpPort
from infrastructure.research.api_research_provider_support import decode_result, expired

_ACTION_STATUSES = frozenset({401, 403, 429})
_REASONS = {
    401: "provider_unauthorized",
    403: "provider_forbidden",
    429: "provider_rate_limited",
}
type Clock = Callable[[], float]


@final
class ApiResearchProvider:
    """Decode provider responses into complete, action, or retryable outcomes."""

    def __init__(
        self,
        http: HttpPort,
        *,
        url: str,
        headers: Mapping[str, str] | None = None,
        max_attempts: int = 3,
        retry_delay: float = 0.0,
        clock: Clock = monotonic,
    ) -> None:
        if not url or "\x00" in url:
            raise ValueError("provider url must be a non-empty string")
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least one")
        if not math.isfinite(retry_delay) or retry_delay < 0:
            raise ValueError("retry_delay must be finite and non-negative")
        self._http: HttpPort = http
        self._url: str = url
        self._headers: Mapping[str, str] = dict(headers or {})
        self._max_attempts: int = max_attempts
        self._retry_delay: float = retry_delay
        self._clock: Clock = clock

    async def run(
        self,
        request: RedactedRequest,
        *,
        deadline: float,
    ) -> ProviderOutcome:
        """Call the provider at most ``max_attempts`` times before ``deadline``."""
        prepared = _http_request(self._url, self._headers, request)
        if self._clock() >= deadline:
            return expired(0)
        attempts = 0
        reason = "provider_unavailable"
        message = ""
        while attempts < self._max_attempts:
            if self._clock() >= deadline:
                return expired(attempts)
            attempts += 1
            try:
                response = await self._send(prepared, deadline)
            except TimeoutError, TransportTimeout:
                reason, message = "provider_timeout", "provider call timed out"
            except (TransportError, OSError) as error:
                reason = "provider_transport"
                message = f"provider transport failed: {type(error).__name__}"
            else:
                if 200 <= response.status < 300:
                    return decode_result(response, attempts=attempts)
                if response.status in _ACTION_STATUSES:
                    return ProviderOutcome.action_required(
                        _REASONS[response.status],
                        f"provider returned HTTP {response.status}",
                        attempts=attempts,
                    )
                if not 500 <= response.status < 600:
                    return ProviderOutcome.retryable_failure(
                        f"provider_http_{response.status}",
                        f"provider returned HTTP {response.status}",
                        attempts=attempts,
                    )
                reason = f"provider_http_{response.status}"
                message = f"provider returned HTTP {response.status}"
            if attempts >= self._max_attempts or not await self._wait(deadline):
                break
        if self._clock() >= deadline:
            return expired(attempts)
        return ProviderOutcome.retryable_failure(reason, message, attempts=attempts)

    async def _send(self, request: HttpRequest, deadline: float) -> HttpResponse:
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise TimeoutError("provider deadline has expired")
        async with asyncio.timeout(remaining):
            return await self._http.send(request)

    async def _wait(self, deadline: float) -> bool:
        now = self._clock()
        if now >= deadline:
            return False
        if self._retry_delay <= 0:
            return True
        if deadline - now <= self._retry_delay:
            return False
        await asyncio.sleep(self._retry_delay)
        return self._clock() < deadline


def _http_request(
    url: str,
    headers: Mapping[str, str],
    request: RedactedRequest,
) -> HttpRequest:
    payload: dict[str, JsonValue] = {
        "context": list(request.fields),
        "focus": request.focus,
        "mode": request.mode,
    }
    merged = {"content-type": "application/json", **headers}
    return HttpRequest(
        url=url,
        body=JsonSerializer.dumps(payload).encode("utf-8"),
        headers=merged,
    )


__all__ = [
    "ApiResearchProvider",
    "HttpPort",
    "HttpRequest",
    "HttpResponse",
    "ProviderOutcome",
    "RedactedRequest",
    "TransportError",
    "TransportTimeout",
    "decode_result",
]
