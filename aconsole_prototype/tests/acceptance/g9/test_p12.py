"""P12: Cursor terminal events and only its native approval capability.

The recorded transcript yields its visible lines and the projected
waiting_approval -> idle states. Every byte cut gives the same items. An
automatic Allow needs an approval protocol Cursor does not have, so it is
refused before a profile can start. The echoed ``y`` is content: it neither
hides the pending approval nor starts a new turn.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from contracts.stream_dto import StreamItem
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.agent_profile_dto import AgentProfile
from infrastructure.agents.cursor_adapter import (
    IDLE,
    LINE_KIND,
    NATIVE,
    SOURCE,
    STATUS_KIND,
    WAITING_APPROVAL,
    WORKING,
    AgentCapabilities,
    CursorEvent,
    CursorState,
    CursorStreamAdapter,
    capabilities,
    normalize_cursor,
)

_TAB = "tab-p12"
_CASES = (
    Path(__file__).resolve().parents[4]
    / ".project"
    / "docs"
    / "plan"
    / "reference"
    / "cli-cases.json"
)


def test_recorded_transcript_projects_lines_and_native_status() -> None:
    caps = capabilities()
    assert caps.native_only is True
    assert caps.approval_mode == "native_only"
    assert caps.modes == frozenset({NATIVE})
    assert caps.permissions == frozenset({NATIVE})
    assert caps.with_permissions(native_only=True) == caps
    assert caps.supports_mode(NATIVE) is True
    assert caps.supports_mode("auto-allow") is False
    assert not {"hooks", "approval_protocol", "stream_json"} & caps.protocols

    chunks, expected = _cursor_screen()
    state = CursorState()
    items = normalize_cursor(
        _TAB,
        CursorEvent(screen_chunks=tuple(chunk.encode() for chunk in chunks), state=state),
    )

    lines = [_payload(item)["text"] for item in items if item.kind == LINE_KIND]
    assert lines == ["Approve action? [y/N]", "y", expected]
    statuses = [_payload(item)["status"] for item in items if item.kind == STATUS_KIND]
    assert statuses == [WAITING_APPROVAL, IDLE]
    assert [item.tab_id for item in items] == [_TAB] * len(items)
    assert [item.source for item in items] == [SOURCE] * len(items)
    assert items[-1].kind == LINE_KIND
    assert _payload(items[-1])["text"] == expected == "Done"
    assert state.last_visible_line == expected
    assert state.status == IDLE
    assert state.turns == 0


def test_every_byte_cut_between_chunks_gives_the_same_items() -> None:
    chunks, expected = _cursor_screen()
    raw = b"".join(chunk.encode() for chunk in chunks)
    whole_state = CursorState()
    whole = normalize_cursor(_TAB, CursorEvent(chunks=(raw,), state=whole_state))

    split_state = CursorState()
    adapter = CursorStreamAdapter(_TAB, state=split_state)
    split = tuple(
        item
        for index in range(len(raw))
        for item in adapter.feed(_TAB, CursorEvent(chunk=raw[index : index + 1]))
    )

    assert split == whole
    assert adapter.last_visible_line == expected
    assert adapter.status == IDLE
    assert _payload(split[-1])["text"] == expected


def test_automatic_allow_is_refused_before_a_profile_starts() -> None:
    caps = capabilities()
    for mode in ("auto-allow", "auto_allow", "full-auto", "allow", "hooks", "stream"):
        with pytest.raises(AconsoleError) as caught:
            _ = caps.require_mode(mode)
        error = caught.value
        assert error.code is ErrorCode.POLICY_UNSUPPORTED
        assert error.details.get("check") == "mode"
        assert error.details.get("native_only") is True
        assert mode not in caps.modes

    assert caps.require_mode(NATIVE) == NATIVE
    assert caps.require_mode("native_only") == NATIVE

    wider = AgentCapabilities(
        modes=frozenset({NATIVE, "auto-allow"}),
        permissions=frozenset({NATIVE, "allow"}),
        native_only=False,
    )
    assert wider.supports_mode("auto-allow") is False
    narrow = wider.with_permissions(native_only=True)
    assert narrow.modes == frozenset({NATIVE})
    assert narrow.permissions == frozenset({NATIVE})
    assert narrow.native_only is True

    profile = AgentProfile(
        profile_id="cursor",
        argv=("/usr/bin/agent",),
        mode="auto-allow",
        supported_modes=frozenset(caps.modes),
    )
    assert profile.mode_supported is False


def test_echoed_answer_is_not_a_new_turn_and_done_finishes() -> None:
    adapter = CursorStreamAdapter(_TAB)
    opened = adapter.feed(
        _TAB,
        CursorEvent(chunk=b"Approve action? [y/N]\r\n"),
    )
    assert [item.kind for item in opened] == [STATUS_KIND, LINE_KIND]
    assert _payload(opened[0])["status"] == WAITING_APPROVAL
    assert _payload(opened[1])["text"] == "Approve action? [y/N]"
    assert adapter.status == WAITING_APPROVAL
    assert adapter.turns == 0

    assert adapter.feed(_TAB, CursorEvent(input="y")) == ()
    assert adapter.status == WAITING_APPROVAL
    assert adapter.turns == 0
    assert adapter.feed(_TAB, CursorEvent(input="\r")) == ()
    assert adapter.status == WAITING_APPROVAL
    assert adapter.turns == 0
    assert adapter.state.expected_echo == "y"

    echo = adapter.feed(_TAB, CursorEvent(chunk=b"y\r\n"))
    assert [item.kind for item in echo] == [LINE_KIND]
    assert _payload(echo[0])["text"] == "y"
    assert adapter.state.expected_echo is None
    assert adapter.status == WAITING_APPROVAL
    assert adapter.turns == 0

    finished = adapter.feed(_TAB, CursorEvent(chunk=b"\x1b[2KDone\r\n\x1b[?25h"))
    assert [item.kind for item in finished] == [STATUS_KIND, LINE_KIND]
    assert [item.tab_id for item in finished] == [_TAB, _TAB]
    assert _payload(finished[0])["status"] == IDLE
    assert _payload(finished[1])["text"] == "Done"
    assert adapter.status == IDLE
    assert adapter.turns == 0

    started = adapter.feed(_TAB, CursorEvent(input="fix the bug\r"))
    assert [item.kind for item in started] == [STATUS_KIND]
    assert _payload(started[0])["status"] == WORKING
    assert adapter.status == WORKING
    assert adapter.turns == 1


def test_clean_line_input_and_rejected_tab_are_explicit() -> None:
    state = CursorState()
    items = normalize_cursor(_TAB, CursorEvent(line="Done", state=state))
    assert [item.kind for item in items] == [STATUS_KIND, LINE_KIND]
    assert _payload(items[-1])["text"] == "Done"
    assert state.status == IDLE

    with pytest.raises(ValueError):
        _ = normalize_cursor("", CursorEvent(line="Done"))
    with pytest.raises(ValueError):
        _ = CursorStreamAdapter().push(CursorEvent(line="Done"))


def _cursor_screen() -> tuple[list[str], str]:
    root = JsonSerializer.loads(_CASES.read_text(encoding="utf-8"))
    assert isinstance(root, dict)
    cursor = root["cursor"]
    assert isinstance(cursor, dict)
    raw_chunks = cursor["screen_chunks"]
    expected = cursor["expected_last_visible_line"]
    assert isinstance(raw_chunks, list)
    assert isinstance(expected, str)
    chunks = [chunk for chunk in raw_chunks if isinstance(chunk, str)]
    assert len(chunks) == len(raw_chunks)
    return chunks, expected


def _payload(item: StreamItem) -> dict[str, JsonValue]:
    payload = JsonSerializer.loads(item.payload_json)
    assert isinstance(payload, dict)
    return payload
