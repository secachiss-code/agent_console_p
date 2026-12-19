"""List and answer OpenCode permission requests through its background service.

OpenCode 2.x runs one background server per user; the TUI in a session tab is
its client. ``~/.local/state/opencode/service.json`` holds the server URL and
password (HTTP Basic, user ``opencode``). Pending requests of a folder come
from ``GET /api/permission/request?location[directory]=<dir>``; a reply goes
to ``POST /api/session/<id>/permission/<request>/reply`` with ``once`` or
``reject``. The TUI closes its own dialog when the reply lands.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import urllib.parse
from pathlib import Path
from typing import final

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue

_DIR = re.compile(r'^\s*OPENCODE_DIR="([^"]+)"', re.MULTILINE)
_HOME = re.compile(r"HOME=([^\s\"']+)")


def service_files(executable: Path) -> tuple[Path, ...]:
    """Candidate ``service.json`` paths for the OpenCode behind ``executable``."""
    found: list[Path] = []
    try:
        head = executable.read_bytes()[:4096].decode("utf-8", errors="replace")
    except OSError:
        head = ""
    if head.startswith("#!"):
        for pattern in (_DIR, _HOME):
            match = pattern.search(head)
            if match:
                found.append(Path(match.group(1)) / ".local/state/opencode/service.json")
    state = os.environ.get("XDG_STATE_HOME")
    if state:
        found.append(Path(state) / "opencode/service.json")
    found.append(Path.home() / ".local/state/opencode/service.json")
    return tuple(dict.fromkeys(found))


@final
class OpenCodePermissions:
    def __init__(self, executable: Path | None) -> None:
        self._files = service_files(executable) if executable is not None else ()
        self._url = ""
        self._auth = ""

    @classmethod
    def direct(cls, url: str, password: str) -> OpenCodePermissions:
        """A client of one known server (AConsole's private server of a tab)."""
        client = cls(None)
        client._url = url.rstrip("/")
        client._auth = "Basic " + base64.b64encode(f"opencode:{password}".encode()).decode()
        return client

    def reachable(self, directory: str) -> bool:
        query = urllib.parse.urlencode({"location[directory]": directory})
        return isinstance(self.request("GET", f"/api/permission/request?{query}"), dict)

    def pending(self, directory: str) -> list[dict[str, JsonValue]] | None:
        """Open requests of ``directory``; ``None`` when the server gave no valid list."""
        query = urllib.parse.urlencode({"location[directory]": directory})
        document = self.request("GET", f"/api/permission/request?{query}")
        data = document.get("data") if isinstance(document, dict) else None
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) \
            else None

    def reply(self, session_id: str, request_id: str, decision: str, message: str) -> bool:
        path = (f"/api/session/{urllib.parse.quote(session_id)}/permission/"
                f"{urllib.parse.quote(request_id)}/reply")
        body: JsonValue = {"decision": decision, "message": message} if message \
            else {"decision": decision}
        return self.request("POST", path, body) is not None

    def request(self, method: str, path: str, body: JsonValue = None) -> JsonValue | None:
        for attempt in range(2):
            if self._files and (not self._url or attempt):
                self._load()
            if not self._url:
                return None
            try:
                url = urllib.parse.urlsplit(self._url + path)
                if url.scheme not in ("http", "https") or not url.hostname:
                    return None
                target = url.path + (f"?{url.query}" if url.query else "")
                data = None if body is None else json.dumps(body).encode()
                headers = {"Authorization": self._auth, "Content-Type": "application/json"}
                connection: http.client.HTTPConnection
                if url.scheme == "https":
                    connection = http.client.HTTPSConnection(url.hostname, url.port, timeout=5)
                else:
                    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=5)
                try:
                    connection.request(method, target, body=data, headers=headers)
                    with connection.getresponse() as response:
                        if not 200 <= response.status < 300:
                            continue
                        raw: bytes = response.read()
                    return JsonSerializer.loads(raw.decode("utf-8")) if raw else {}
                finally:
                    connection.close()
            except (OSError, ValueError, AconsoleError, http.client.HTTPException):
                continue
        return None

    def _load(self) -> None:
        self._url = ""
        for file in self._files:
            try:
                document = JsonSerializer.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError, AconsoleError):
                continue
            if not isinstance(document, dict):
                continue
            url, password = document.get("url"), document.get("password")
            if isinstance(url, str) and isinstance(password, str) and url.startswith("http"):
                token = base64.b64encode(f"opencode:{password}".encode()).decode()
                self._url, self._auth = url.rstrip("/"), f"Basic {token}"
                return
