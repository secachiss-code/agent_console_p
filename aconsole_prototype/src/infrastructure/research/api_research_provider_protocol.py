"""HTTP port for the K08 research provider.

The adapter never imports a network client. Production supplies one
implementation of :class:`HttpPort`; acceptance tests supply a local fake so a
CI run cannot reach an external host. The port receives one already-built
``HttpRequest`` and returns a status plus body; decoding and outcome mapping
stay inside the provider.
"""

from __future__ import annotations

from typing import Protocol

from infrastructure.research.api_research_provider_http_dto import (
    HttpRequest,
    HttpResponse,
)


class HttpPort(Protocol):
    """Send one prepared request to a provider endpoint."""

    async def send(self, request: HttpRequest) -> HttpResponse:
        """Return the response, or raise ``TransportError``/``TimeoutError``."""
        ...


__all__ = ["HttpPort"]
