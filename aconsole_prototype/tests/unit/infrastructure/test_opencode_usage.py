from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import final, override
from urllib.parse import parse_qs, urlparse

from infrastructure.agents.opencode_permission_client import OpenCodePermissions
from infrastructure.agents.opencode_usage import child_sessions, create_session, read_session
from infrastructure.agents.usage_log_dto import UsageCursor, UsageLogKind, UsageSource

_SOURCE = UsageSource(kind=UsageLogKind.OPENCODE_SESSION, provider_session_id="oc", session_id="s")


def _message(number: int, *, done: bool = True) -> dict[str, object]:
    time = {"created": 1000 + number, **({"completed": 2000 + number} if done else {})}
    return {"id": f"m{number:03d}", "type": "assistant", "time": time,
            "model": {"providerID": "go", "id": "flash"},
            "tokens": {"input": 10, "output": 2, "reasoning": 3,
                       "cache": {"read": 100, "write": 1}}}


@final
class _Server:
    def __init__(self) -> None:
        self.messages: list[dict[str, object]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                url = urlparse(self.path)
                query = {key: values[0] for key, values in parse_qs(url.query).items()}
                if url.path.endswith("/message"):
                    rows, at = outer.messages[::-1], int(query.get("cursor", "0"))
                    size = int(query["limit"])
                    following = str(at + size) if at + size < len(rows) else None
                    self._send({"data": rows[at:at + size], "cursor": {"next": following}})
                else:
                    self._send({"data": [{"id": "kid"}], "cursor": {"next": None}})

            def do_POST(self) -> None:
                self._send({"data": {"id": "fresh"}})

            def _send(self, body: object) -> None:
                raw = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                _ = self.wfile.write(raw)

            @override
            def log_message(self, format: str, *args: object) -> None:
                return

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.client = OpenCodePermissions.direct(
            f"http://127.0.0.1:{self._http.server_port}", "pw")

    def __enter__(self) -> _Server:
        threading.Thread(target=self._http.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_: object) -> None:
        self._http.shutdown()
        self._http.server_close()


def test_finished_messages_are_read_once_over_several_pages() -> None:
    with _Server() as server:
        server.messages = [_message(number) for number in range(120)]
        first = read_session(server.client, _SOURCE, "prj", UsageCursor())
        assert len(first.events) == 120
        assert (first.cursor.last_message, first.unfinished) == ("m119", False)
        event = first.events[0]
        assert (event.fresh_input_tokens, event.cache_read_tokens, event.cache_write_tokens,
                event.output_tokens, event.model_name) == (10, 100, 1, 5, "go/flash")

        server.messages.append(_message(120, done=False))
        waiting = read_session(server.client, _SOURCE, "prj", first.cursor)
        assert (waiting.events, waiting.unfinished) == ((), True)
        assert waiting.cursor == first.cursor

        server.messages[-1] = _message(120)
        server.messages.extend(_message(number) for number in range(121, 140))
        rest = read_session(server.client, _SOURCE, "prj", waiting.cursor)
        assert [e.upstream_event_id for e in rest.events] == [f"m{n:03d}" for n in range(120, 140)]


def test_sessions_are_created_and_children_listed() -> None:
    with _Server() as server:
        assert create_session(server.client) == "fresh"
        assert child_sessions(server.client, "oc") == ("kid",)
    assert create_session(server.client) is None
