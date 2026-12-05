"""P11: OpenCode SSE updates become ordered, tab-bound StreamItems.

The recorded SSE fixture yields exactly working -> waiting_approval -> working
-> idle. A repeated start and a successful child are suppressed, while a
child permission still moves the root tab. Two pending permission IDs keep
the status at ``waiting_approval`` until the last reply. A malformed line
between two valid updates never stops the stream.
"""

from __future__ import annotations

from pathlib import Path

from contracts.stream_dto import StreamItem
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.opencode_adapter import (
    SESSION_CREATED,
    SOURCE,
    STATUS_KIND,
    WORKING,
    OpenCodeEvent,
    OpenCodeState,
    OpenCodeStreamAdapter,
    normalize_opencode,
)
from infrastructure.agents.opencode_session_adapter import (
    PERMISSION_ASKED,
    PERMISSION_REPLIED,
)
from infrastructure.agents.opencode_stream_item import IDLE, WAITING_APPROVAL

_TAB = "tab-p11"
_CASES = (
    Path(__file__).resolve().parents[4]
    / ".project"
    / "docs"
    / "plan"
    / "reference"
    / "cli-cases.json"
)


def test_recorded_sse_sequence_normalizes_expected_states() -> None:
    fixture = _opencode_fixture()
    expected = fixture["expected_states"]
    assert isinstance(expected, list)
    state = OpenCodeState()

    items = tuple(
        item
        for line in _sse_lines()
        for item in normalize_opencode(_TAB, OpenCodeEvent(line=line, state=state))
    )

    assert [item.kind for item in items] == [STATUS_KIND] * 4
    assert [item.tab_id for item in items] == [_TAB] * 4
    assert [item.source for item in items] == [SOURCE] * 4
    assert [_payload(item)["status"] for item in items] == expected
    assert state.status == IDLE
    assert state.root_session_id == "root"
    assert state.pending_ids() == ()


def test_stream_adapter_suppresses_repeats_and_survives_malformed_json() -> None:
    adapter = OpenCodeStreamAdapter(_TAB)
    items: list[StreamItem] = []
    for line in _sse_lines():
        items.extend(adapter.feed(_TAB, line))
    items.extend(adapter.feed(_TAB, "data: not-json"))
    items.extend(adapter.feed(_TAB, b"data: {\xff}"))

    assert [_payload(item)["status"] for item in items] == [
        WORKING,
        WAITING_APPROVAL,
        WORKING,
        IDLE,
    ]
    assert len(items) == 4
    assert adapter.status == IDLE

    broken = OpenCodeStreamAdapter(_TAB)
    first: dict[str, JsonValue] = {
        "type": "session.execution.started",
        "data": {"sessionID": "root"},
    }
    second: dict[str, JsonValue] = {
        "type": "session.execution.succeeded",
        "data": {"sessionID": "root"},
    }
    raw = "data: " + _line(first) + "\ndata: not-json\ndata: " + _line(second)
    statuses = [_payload(item)["status"] for item in broken.feed(_TAB, raw)]
    assert statuses == [WORKING, IDLE]


def test_properties_win_over_data_and_old_data_fixture_still_works() -> None:
    adapter = OpenCodeStreamAdapter()
    both: dict[str, JsonValue] = {
        "type": "session.execution.started",
        "properties": {"sessionID": "new-root"},
        "data": {"sessionID": "old-root"},
    }
    (started,) = adapter.feed(_TAB, both)
    assert _payload(started)["status"] == WORKING
    assert adapter.root_session_id == "new-root"

    old_root: dict[str, JsonValue] = {
        "type": "session.execution.succeeded",
        "data": {"sessionID": "old-root"},
    }
    assert adapter.feed(_TAB, old_root) == ()
    assert adapter.status == WORKING

    new_root: dict[str, JsonValue] = {
        "type": "session.execution.succeeded",
        "data": {"sessionID": "new-root"},
    }
    (finished,) = adapter.feed(_TAB, new_root)
    assert _payload(finished)["status"] == IDLE


def test_two_permissions_keep_waiting_until_the_last_reply() -> None:
    adapter = OpenCodeStreamAdapter(_TAB)
    assert (
        _payload(adapter.feed(_TAB, _event("session.execution.started", "root"))[0])["status"]
        == WORKING
    )
    assert adapter.feed(_TAB, _event("session.created", "kid", parent="root")) == ()

    (first,) = adapter.feed(_TAB, _event(PERMISSION_ASKED, "kid", request="p1"))
    second = adapter.feed(_TAB, _event(PERMISSION_ASKED, "kid", request="p2"))
    assert second == ()
    assert adapter.status == WAITING_APPROVAL
    assert adapter.pending_permissions == ("p1", "p2")
    assert adapter.feed(_TAB, _event("session.execution.failed", "root")) == ()
    session_status: dict[str, JsonValue] = {
        "type": "session.status",
        "data": {"status": "busy"},
    }
    assert adapter.feed(_TAB, session_status) == ()
    assert adapter.status == WAITING_APPROVAL

    first_payload = _payload(first)
    assert first_payload["status"] == WAITING_APPROVAL
    assert first_payload["request_id"] == "p1"
    assert first_payload["session_id"] == "kid"
    assert first_payload["parent_session_id"] == "root"
    assert first_payload["root_session_id"] == "root"
    assert first_payload["permission"] == {"id": "p1", "sessionID": "kid"}

    after_first = adapter.feed(
        _TAB,
        _event(PERMISSION_REPLIED, "kid", request="p1", response="allow"),
    )
    assert after_first == ()
    assert adapter.status == WAITING_APPROVAL
    assert adapter.pending_permissions == ("p2",)

    assert (
        adapter.feed(
            _TAB,
            _event(PERMISSION_REPLIED, "kid", request="unknown", response="allow"),
        )
        == ()
    )
    assert adapter.status == WAITING_APPROVAL
    assert adapter.pending_permissions == ("p2",)

    (last,) = adapter.feed(
        _TAB,
        _event(PERMISSION_REPLIED, "kid", request="p2", response="deny"),
    )
    last_payload = _payload(last)
    assert last_payload["status"] == WORKING
    assert last_payload["request_id"] == "p2"
    assert last_payload["response"] == "deny"
    assert adapter.pending_permissions == ()

    (finished,) = adapter.feed(_TAB, _event("session.execution.succeeded", "root"))
    assert _payload(finished)["status"] == IDLE


def test_child_completion_does_not_finish_the_parent_turn() -> None:
    adapter = OpenCodeStreamAdapter(_TAB)
    _ = adapter.feed(_TAB, _event("session.execution.started", "root"))
    _ = adapter.feed(_TAB, _event(SESSION_CREATED, "kid", parent="root"))
    assert adapter.feed(_TAB, _event("session.execution.started", "kid")) == ()
    assert adapter.feed(_TAB, _event("session.execution.succeeded", "kid")) == ()
    assert adapter.status == WORKING

    (permission,) = adapter.feed(_TAB, _event(PERMISSION_ASKED, "kid", request="p1"))
    assert _payload(permission)["parent_session_id"] == "root"
    assert adapter.status == WAITING_APPROVAL

    repeated = adapter.feed(_TAB, _event("session.execution.started", "root"))
    assert repeated == ()
    assert adapter.status == WAITING_APPROVAL

    (resumed,) = adapter.feed(
        _TAB,
        _event(PERMISSION_REPLIED, "kid", request="p1", response="once"),
    )
    assert _payload(resumed)["status"] == WORKING
    (finished,) = adapter.feed(_TAB, _event("session.execution.succeeded", "root"))
    assert _payload(finished)["status"] == IDLE


def _event(
    event_type: str,
    session: str,
    *,
    parent: str | None = None,
    request: str | None = None,
    response: str | None = None,
) -> dict[str, JsonValue]:
    data: dict[str, JsonValue] = {"sessionID": session}
    if parent is not None:
        data["parentID"] = parent
    if request is not None:
        data["id" if event_type == PERMISSION_ASKED else "requestID"] = request
    if response is not None:
        data["response"] = response
    return {"type": event_type, "data": data}


def _line(body: dict[str, JsonValue]) -> str:
    return _dump(body)


def _dump(value: JsonValue) -> str:
    return JsonSerializer.dumps(value)


def _payload(item: StreamItem) -> dict[str, JsonValue]:
    payload = JsonSerializer.loads(item.payload_json)
    assert isinstance(payload, dict)
    return payload


def _sse_lines() -> tuple[str, ...]:
    lines = _opencode_fixture()["sse_lines"]
    assert isinstance(lines, list)
    return tuple(line for line in lines if isinstance(line, str))


def _opencode_fixture() -> dict[str, JsonValue]:
    root = JsonSerializer.loads(_CASES.read_text(encoding="utf-8"))
    assert isinstance(root, dict)
    opencode = root["opencode"]
    assert isinstance(opencode, dict)
    return opencode
