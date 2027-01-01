"""Issue and verify credentials for the daemon's loopback browser client."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from http.cookies import CookieError, SimpleCookie
from secrets import compare_digest, token_urlsafe
from typing import final

from bootstrap.agent_discovery import discover_agents

LOCAL = "local"
"""The context of the control connection; it needs no open project."""


@final
class BrowserAccess:
    """One daemon-local credential. ``project_id`` is the project used last, or ``local``."""

    def __init__(self, project_id: str, profiles: tuple[str, ...] = ()) -> None:
        self.project_id: str = project_id
        self.project_root: str | None = None
        self.setup_enabled: bool = False
        self.profiles = profiles
        self.epoch_of: Callable[[str], str | None] = (
            lambda project: "" if project == self.project_id else None)
        """The generation of a project that accepts connections."""
        self._token: str = token_urlsafe(32)
        self._cookie_name: str = ""
        self._origins: frozenset[str] = frozenset()

    def bind(self, port: int) -> None:
        self._cookie_name = f"aconsole_{port}"
        self._origins = frozenset(
            f"http://{host}:{port}" for host in ("127.0.0.1", "localhost", "[::1]")
        )

    def origin_allowed(self, origin: str) -> bool:
        return origin in self._origins

    def host_allowed(self, headers: Mapping[str, str]) -> bool:
        """Refuse a page whose own name was pointed at this address (DNS rebinding)."""
        host = headers.get("host")
        return host is None or self.origin_allowed(f"http://{host}")

    def bootstrap(self, headers: Mapping[str, str]) -> dict[str, object] | None:
        origin = f"http://{headers.get('host', '')}"
        if not self.origin_allowed(origin) or headers.get("sec-fetch-site") != "same-origin":
            return None
        return {
            "wsUrl": "/ws",
            "projectId": self.project_id,
            "projectRoot": self.project_root,
            "profiles": self.profiles,
            "setup": self.setup_enabled,
            "agents": discover_agents() if self.setup_enabled else (),
        }

    def cookie_header(self) -> str:
        return f"{self._cookie_name}={self._token}; Path=/ws; HttpOnly; SameSite=Strict"

    def token(self, headers: Mapping[str, str]) -> str:
        cookies: SimpleCookie = SimpleCookie()
        try:
            cookies.load(headers.get("cookie", ""))
        except CookieError:
            return ""
        cookie = cookies.get(self._cookie_name)
        return cookie.value if cookie is not None else ""

    def authorize(self, origin: str, token: str, project_id: str) -> bool:
        return (
            self.origin_allowed(origin)
            and self.epoch_of(project_id) is not None
            and compare_digest(token.encode(), self._token.encode())
        )
