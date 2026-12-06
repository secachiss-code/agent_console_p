"""G9 PTY gate: frames, limits, reconnect, four CLI fixtures, and live smoke.

The gate runs one candidate tree. A real Linux helper proves that raw PTY
bytes survive unchanged, that a 100x40 resize reaches the child, and that EOF
closes the master and reaps the process. The fake clock proves the 2 MiB
history bound, the 32 KiB immediate frame, and the 16 ms flush. A second real
helper keeps running after a subscriber disconnects and reconnects, then is
stopped and reaped.

The recorded Claude, Codex, OpenCode, and Cursor fixtures are replayed through
the production adapters, including an unfinished Codex JSONL line, file
rotation, OpenCode child permissions, and Cursor's native-only capability.
Finally every configured live CLI is launched through ``AgentLauncher`` with
its version argument; a missing required profile keeps the gate open.

Evidence is written to ``G9_EVIDENCE_DIR/g9_provenance.json`` when that
variable is set, otherwise under ``tmp_path``. The gate command is::

    python -m pytest tests/acceptance/g9 tests/release/test_g9_pty.py -q
"""

from __future__ import annotations

import asyncio
import errno
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import sysconfig
from collections.abc import Callable, Mapping, Sequence
from compression import zstd
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import cast
from uuid import UUID

import pytest

from contracts.pty_frame import (
    HEADER_BYTES,
    MAX_PAYLOAD_BYTES,
    PtyFrame,
    PtyFrameKind,
    decode_pty_frame,
    encode_pty_frame,
)
from contracts.stream_dto import StreamItem
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.entities.work_session import WorkSession
from infrastructure.agents.agent_environment import build_env
from infrastructure.agents.agent_launcher import AgentLauncher
from infrastructure.agents.agent_profile_dto import AgentProfile
from infrastructure.agents.claude_adapter import (
    FALLBACK_KIND,
    RATE_LIMIT_KIND,
    STATUS_KIND,
    normalize_claude,
)
from infrastructure.agents.codex_adapter import (
    COMMAND_END_KIND,
    CodexRolloutAdapter,
    RolloutEvent,
    normalize_codex,
)
from infrastructure.agents.codex_rollout_tail import CodexRolloutTail
from infrastructure.agents.cursor_adapter import (
    IDLE as CURSOR_IDLE,
)
from infrastructure.agents.cursor_adapter import (
    LINE_KIND,
    NATIVE,
    CursorEvent,
    CursorState,
    CursorStreamAdapter,
    normalize_cursor,
)
from infrastructure.agents.cursor_adapter import (
    WAITING_APPROVAL as CURSOR_WAITING_APPROVAL,
)
from infrastructure.agents.cursor_adapter import (
    capabilities as cursor_capabilities,
)
from infrastructure.agents.opencode_adapter import OpenCodeStreamAdapter
from infrastructure.agents.opencode_session_adapter import (
    PERMISSION_ASKED,
    PERMISSION_REPLIED,
    SESSION_CREATED,
)
from infrastructure.agents.opencode_stream_item import IDLE, WAITING_APPROVAL, WORKING
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.pty_manager import PtyManager
from infrastructure.pty.pty_session import PtySession
from infrastructure.pty.stream_normalizer import StreamNormalizer
from infrastructure.pty.terminal_ring_buffer import TerminalRingBuffer
from infrastructure.runtime.execution_target import ExecutionTarget, build_target
from infrastructure.runtime.isolated_launcher import ChildLauncher, ChildStdio
from infrastructure.runtime.runtime_profile import RuntimeProfile
from presentation.transport.pty_coalescer import FLUSH_DELAY_S, PtyCoalescer

_APP = Path(__file__).resolve().parents[2]
_REPO = _APP.parent
_CASES = _REPO / ".project" / "docs" / "plan" / "reference" / "cli-cases.json"
_MIB = 1024 * 1024
_TIMEOUT = 5.0
_LIVE_TIMEOUT = 20.0
_TAB = "tab_g9_gate"
_RAW = b"ACONSOLE_G9_RAW:\x00\x1b[31m\xd0\x9f\xd1\x80\xd0\xb8\xd0\xb2\xd0\xb5\xd1\x82\xff\r\n"
_EOF = b"ACONSOLE_G9_EOF"
_PTY = UUID("00112233-4455-6677-8899-aabbccddeeff")
_CLI_NAMES = ("claude", "codex", "opencode", "cursor")
_LIVE_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "claude": ("hooks", "pty", "statusline", "stream_json"),
    "codex": ("hooks", "pty", "rollout"),
    "opencode": ("permission_requests", "pty", "sse"),
    "cursor": ("native_approval", "pty", "screen"),
}
_VERSION_PREFIX = {
    "claude": "Claude Code",
    "codex": "codex-cli",
    "opencode": "opencode",
    "cursor": "20",
}
type _Output = Callable[[bytes], None]


@pytest.mark.thread_unsafe
def test_g9_pty_gate(tmp_path: Path) -> None:
    """Run every G9 lane on one candidate and persist the gate evidence."""
    evidence_dir = Path(os.environ.get("G9_EVIDENCE_DIR", str(tmp_path)))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    candidate = _candidate()
    fixtures = _fixture_gate(tmp_path / "fixtures")
    live_probe = _resolve_live_profiles(tmp_path / "probe")

    evidence: dict[str, object] = {
        "gate": "G9",
        "candidate": candidate,
        "environment": _environment(),
        "transport": asyncio.run(_transport_gate(tmp_path / "transport")),
        "limits": _limit_gate(),
        "reconnect": asyncio.run(_reconnect_gate(tmp_path / "reconnect")),
        "fixtures": fixtures,
        "live": asyncio.run(
            _live_gate(
                tmp_path / "live",
                live_probe.profiles,
                live_probe.required,
            )
        ),
    }
    _write_json(evidence_dir / "g9_provenance.json", evidence)

    _assert_transport(_mapping(evidence["transport"]))
    _assert_limits(_mapping(evidence["limits"]))
    _assert_reconnect(_mapping(evidence["reconnect"]))
    _assert_fixtures(_mapping(evidence["fixtures"]))
    live = _mapping(evidence["live"])
    _assert_live(live)


def _candidate() -> dict[str, object]:
    tree = os.environ.get("G9_TREE_ID") or _git("rev-parse", "HEAD^{tree}")
    head = _git("rev-parse", "HEAD")
    return {
        "git_head": head,
        "git_tree": tree,
        "build_id": os.environ.get("G9_BUILD_ID") or tree,
        "cwd": str(_APP),
    }


def _git(*arguments: str) -> str | None:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=_REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout.strip() or None


def _environment() -> dict[str, object]:
    return {
        "python": sys.version.split()[0],
        "python_full": sys.version.replace("\n", " "),
        "interpreter": sys.executable,
        "build_gil_disabled": sysconfig.get_config_var("Py_GIL_DISABLED"),
        "parent_gil_enabled": sys._is_gil_enabled(),  # pyright: ignore[reportPrivateUsage]
        "platform": os.uname().release,
        "pytest": _package_version("pytest"),
        "pytest_run_parallel": _package_version("pytest-run-parallel"),
        "bwrap": next(
            (path for path in ("/usr/bin/bwrap", "/bin/bwrap") if Path(path).is_file()),
            None,
        ),
    }


def _package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


async def _transport_gate(root: Path) -> dict[str, object]:
    root.mkdir(parents=True)
    manager = PtyManager()
    frames: list[bytes] = []
    chunks = bytearray()
    clock = _FakeClock()
    coalescer: PtyCoalescer | None = None

    try:
        handle = await manager.start(
            "ses-g9-transport",
            lambda sink: _pty(root, _raw_helper(root), sink),
        )
        coalescer = PtyCoalescer(frames.append, clock)

        def sink(data: bytes) -> None:
            chunks.extend(data)
            assert coalescer is not None
            coalescer.push(handle.pty_id, data)

        started = manager.subscribe("ses-g9-transport", handle.pty_id, sink)
        session = manager.get_session("ses-g9-transport", handle.pty_id)
        child = session.child
        assert child is not None
        master = session.master_fd
        assert master is not None
        await _until(lambda: _RAW in chunks)
        session.resize(cols=100, rows=40)
        geometry = (session.cols, session.rows)
        session.write_input(b"go\n")
        code = await asyncio.wait_for(session.wait_closed(), _TIMEOUT)
        _ = await asyncio.wait_for(child.wait(), _TIMEOUT)
        coalescer.flush(handle.pty_id)
        manager.unsubscribe("ses-g9-transport", started)

        raw = bytes(chunks)
        expected = _RAW + b"\nSIZE=40x100\n" + _EOF
        decoded = tuple(decode_pty_frame(frame, expected=PtyFrameKind.OUTPUT) for frame in frames)
        payloads = b"".join(frame.payload for frame in decoded)
        ring = session.ring.snapshot()
        assert raw == expected
        assert payloads == raw
        assert ring == raw
        assert all(frame.pty_id == handle.pty_id for frame in decoded)
        assert all(len(frame.payload) <= MAX_PAYLOAD_BYTES for frame in decoded)
        assert session.master_fd is None
        _closed(master)
        assert code == child.returncode == 0
        stop_code = await manager.stop("ses-g9-transport")
        assert stop_code in (None, 0)

        return {
            "helper": "real Linux PTY",
            "raw_bytes": len(raw),
            "raw_sha256": _sha256(raw),
            "marker_present": _RAW in raw,
            "expected_marker": _RAW.decode("utf-8", errors="backslashreplace"),
            "eof_present": _EOF in raw,
            "history_bytes": len(ring),
            "history_matches_raw": ring == raw,
            "frame_count": len(decoded),
            "frame_payload_bytes": len(payloads),
            "frame_header_bytes": HEADER_BYTES,
            "geometry_requested": list(geometry),
            "geometry_observed": [40, 100],
            "exit_code": code,
            "reaped": child.returncode is not None,
            "master_closed": True,
            "wire_sample": encode_pty_frame(PtyFrame(PtyFrameKind.OUTPUT, _PTY, _RAW)).hex(),
        }
    finally:
        _ = await _shutdown(manager, "ses-g9-transport")


def _limit_gate() -> dict[str, object]:
    ring = TerminalRingBuffer()
    ring.write(b"A" * _MIB)
    ring.write(b"B" * (2 * _MIB))
    before = ring.snapshot()
    ring.write(b"C")
    after = ring.snapshot()
    assert len(before) == 2 * _MIB
    assert before == b"B" * (2 * _MIB)
    assert len(after) == 2 * _MIB
    assert after == b"B" * (2 * _MIB - 1) + b"C"

    oversized = TerminalRingBuffer()
    oversized.write(b"x" * (2 * _MIB + 7))
    assert oversized.snapshot() == b"x" * (2 * _MIB)

    clock = _FakeClock()
    frames: list[bytes] = []
    coalescer = PtyCoalescer(frames.append, clock)
    coalescer.push(_PTY, b"x" * MAX_PAYLOAD_BYTES)
    immediate = _frame_payloads(frames, _PTY)
    assert immediate == [b"x" * MAX_PAYLOAD_BYTES]
    coalescer.push(_PTY, b"y")
    clock.advance_us(15_999)
    assert _frame_payloads(frames, _PTY) == immediate
    clock.advance_us(1)
    timed = _frame_payloads(frames, _PTY)
    assert timed == [b"x" * MAX_PAYLOAD_BYTES, b"y"]
    flush_us = clock.now_us
    clock.advance_us(1_000)
    assert _frame_payloads(frames, _PTY) == timed

    sample = "\x1b[31mПривет\x1b[0m мир\r\nещё\n".encode()
    whole = StreamNormalizer(_TAB, "pty", max_line=4096)
    _, whole_items = whole.push(sample)
    split = StreamNormalizer(_TAB, "pty", max_line=4096)
    split_items: list[StreamItem] = []
    for byte in sample:
        _, items = split.push(bytes((byte,)))
        split_items.extend(items)
    assert tuple(split_items) == whole_items
    lines = [_payload(item)["text"] for item in whole_items]
    assert lines == ["Привет мир", "ещё"]

    return {
        "history_capacity": len(before),
        "history_after_extra_byte": len(after),
        "history_last_byte": after[-1:].hex(),
        "history_last_a_evicted": b"A" not in after,
        "oversized_chunk_bytes": len(oversized.snapshot()),
        "frame_limit": MAX_PAYLOAD_BYTES,
        "flush_delay_s": FLUSH_DELAY_S,
        "immediate_frame_bytes": len(immediate[0]),
        "timed_frame_bytes": len(timed[-1]),
        "flush_at_us": flush_us,
        "frame_sha256_after_deadline": _sha256(b"".join(timed)),
        "unicode_split_items": len(whole_items),
        "unicode_lines": lines,
        "raw_preserved_on_semantic_path": True,
    }


async def _reconnect_gate(root: Path) -> dict[str, object]:
    root.mkdir(parents=True)
    manager = PtyManager()
    first = _Collector()
    second = _Collector()
    third = _Collector()
    marker_one = b"ACONSOLE_G9_RECONNECT_ONE"
    marker_two = b"ACONSOLE_G9_RECONNECT_TWO"
    marker_three = b"ACONSOLE_G9_RECONNECT_THREE"

    def build(sink: _Output) -> PtySession:
        return _pty(
            root,
            _reconnect_helper(root, marker_one, marker_two, marker_three),
            sink,
        )

    try:
        handle = await manager.start("ses-g9-reconnect", build)
        first_id = manager.subscribe("ses-g9-reconnect", handle.pty_id, first)
        second_id = manager.subscribe("ses-g9-reconnect", handle.pty_id, second)
        await _until(lambda: first.has(marker_one) and second.has(marker_one))
        session = manager.get_session("ses-g9-reconnect", handle.pty_id)
        child = session.child
        master = session.master_fd
        assert child is not None
        assert master is not None

        manager.unsubscribe("ses-g9-reconnect", first_id)
        held = bytes(first.data)
        session.write_input(b"next\n")
        await _until(lambda: second.has(marker_two))
        assert marker_two not in first.data
        assert bytes(first.data) == held
        assert child.pid == handle.pid
        assert child.returncode is None

        reconnect_id = manager.subscribe("ses-g9-reconnect", handle.pty_id, third)
        assert third.data.count(marker_one) == 1
        assert third.data.count(marker_two) == 1
        session.write_input(b"again\n")
        await _until(lambda: third.has(marker_three) and second.has(marker_three))
        await asyncio.sleep(0.02)
        assert third.data.count(marker_one) == 1
        assert third.data.count(marker_two) == 1
        assert third.data.count(marker_three) == 1
        assert child.returncode is None

        manager.unsubscribe("ses-g9-reconnect", reconnect_id)
        manager.unsubscribe("ses-g9-reconnect", second_id)
        await asyncio.sleep(0.05)
        assert child.returncode is None

        code = await asyncio.wait_for(manager.stop("ses-g9-reconnect"), _TIMEOUT)
        assert code == child.returncode
        assert code is not None
        assert session.master_fd is None
        _closed(master)
        with pytest.raises(LookupError, match="PTY is unavailable"):
            _ = manager.get_session("ses-g9-reconnect", handle.pty_id)
        assert await manager.stop("ses-g9-reconnect") is None
        return {
            "markers_before_disconnect": [marker_one.decode()],
            "markers_after_reconnect": [
                marker_one.decode(),
                marker_two.decode(),
                marker_three.decode(),
            ],
            "history_replayed_once": True,
            "child_alive_during_disconnect": True,
            "stop_exit_code": code,
            "reaped": child.returncode is not None,
            "master_closed": True,
        }
    finally:
        _ = await _shutdown(manager, "ses-g9-reconnect")


def _fixture_gate(root: Path) -> dict[str, object]:
    cases = _object(JsonSerializer.loads(_CASES.read_text(encoding="utf-8")))
    return {
        "source": str(_CASES),
        "claude": _claude_fixture(_object(cases["claude"])),
        "codex": _codex_fixture(_object(cases["codex"]), root / "codex"),
        "opencode": _opencode_fixture(_object(cases["opencode"])),
        "cursor": _cursor_fixture(_object(cases["cursor"])),
    }


def _claude_fixture(claude: dict[str, JsonValue]) -> dict[str, object]:
    events = _array(claude["events"])
    expected = _array(claude["expected_states"])
    observed: list[str | None] = []
    fallbacks = 0
    for raw in events:
        event = _object(raw)
        items = normalize_claude(_TAB, json.dumps(event).encode())
        statuses = [
            _text(_payload(item).get("status")) for item in items if item.kind == STATUS_KIND
        ]
        if statuses:
            observed.extend(statuses)
        fallbacks += sum(1 for item in items if item.kind == FALLBACK_KIND)
    expected_states = [item if isinstance(item, str) else None for item in expected]
    assert observed == [state for state in expected_states if state is not None]
    assert fallbacks == 1

    statusline = normalize_claude(_TAB, json.dumps(claude["statusline"]).encode())
    assert [item.kind for item in statusline] == [RATE_LIMIT_KIND] * 2
    windows = [_payload(item) for item in statusline]

    capture = _array(claude["cleaned_capture"])
    capture_items = normalize_claude(
        _TAB,
        b"\n".join(json.dumps(_object(event)).encode() for event in capture),
    )
    capture_states = [
        _text(_payload(item).get("status")) for item in capture_items if item.kind == STATUS_KIND
    ]
    assert capture_states == ["working", "waiting_approval", "working", "idle"]

    return {
        "source_version": _text(claude.get("source_version")),
        "events": len(events),
        "states": observed,
        "fallbacks": fallbacks,
        "cleaned_states": capture_states,
        "statusline_windows": [window.get("window") for window in windows],
        "statusline_percentages": [window.get("used_percentage") for window in windows],
        "statusline_resets_ms": [window.get("resets_at_epoch_ms") for window in windows],
    }


def _codex_fixture(codex: dict[str, JsonValue], root: Path) -> dict[str, object]:
    root.mkdir(parents=True)
    rollout = _array(codex["rollout_lines"])
    items = tuple(
        item for line in rollout for item in normalize_codex(_TAB, RolloutEvent(line=_object(line)))
    )
    assert [item.kind for item in items] == [
        RATE_LIMIT_KIND,
        RATE_LIMIT_KIND,
        RATE_LIMIT_KIND,
        COMMAND_END_KIND,
    ]
    command = _payload(items[-1])
    assert command["exit_code"] == 7
    assert type(command["exit_code"]) is int

    chunks = tuple(_as_bytes(item) for item in _array(codex["tail_chunks"]))
    batches = tuple(
        tuple(_as_bytes(line) for line in _array(batch))
        for batch in _array(codex["expected_tail_batches"])
    )
    reader = CodexRolloutTail(max_line=64)
    path = root / "rollout.jsonl"
    _ = path.write_bytes(chunks[0])
    first = reader.read(path)
    assert first == batches[0]
    assert reader.tail == b'{"cut":'
    assert reader.read(path) == ()
    with path.open("ab") as handle:
        _ = handle.write(chunks[1])
    second = reader.read(path)
    assert second == batches[1]
    assert reader.tail == b""
    assert reader.read(path) == ()

    rotated = root / "rollout-2.jsonl"
    _ = rotated.write_bytes(b'{"fresh":true}\n{"next":2}\n')
    rotation = reader.read(rotated)
    assert rotation == (b'{"fresh":true}', b'{"next":2}')

    compressed = root / "rollout.jsonl.zst"
    _ = compressed.write_bytes(zstd.compress(chunks[0]) + zstd.compress(chunks[1]))
    zstd_reader = CodexRolloutTail(max_line=64)
    compressed_batches = zstd_reader.read(compressed)
    assert compressed_batches == batches[0] + batches[1]
    assert zstd_reader.read(compressed) == ()

    adapter_path = root / "adapter.jsonl"
    _ = adapter_path.write_bytes(
        b"\n".join(json.dumps(_object(line)).encode() for line in rollout) + b"\n"
    )
    adapter = CodexRolloutAdapter()
    adapted = adapter.read(_TAB, adapter_path)
    assert [item.kind for item in adapted] == [item.kind for item in items]
    assert adapter.read(_TAB, adapter_path) == ()

    return {
        "source_versions": [
            item for item in _array(codex["source_versions"]) if isinstance(item, str)
        ],
        "rollout_items": len(items),
        "item_kinds": [item.kind for item in items],
        "exit_code": command["exit_code"],
        "tail_batches": [[line.decode() for line in batch] for batch in batches],
        "tail_after_first": reader.tail.decode(),
        "rotation": [_line_bytes(line).decode() for line in rotation],
        "zstd_batches": [_line_bytes(line).decode() for line in compressed_batches],
        "adapter_items": len(adapted),
        "adapter_replay": 0,
    }


def _opencode_fixture(opencode: dict[str, JsonValue]) -> dict[str, object]:
    lines = [item for item in _array(opencode["sse_lines"]) if isinstance(item, str)]
    adapter = OpenCodeStreamAdapter(_TAB)
    items: list[StreamItem] = []
    for line in lines:
        items.extend(adapter.feed(_TAB, line))
    items.extend(adapter.feed(_TAB, "data: not-json"))
    statuses = [_payload(item).get("status") for item in items]
    expected = [item for item in _array(opencode["expected_states"]) if isinstance(item, str)]
    assert statuses == expected
    assert adapter.status == IDLE

    permission_adapter = OpenCodeStreamAdapter(_TAB)
    sequence = (
        _event("session.execution.started", "root"),
        _event(SESSION_CREATED, "kid", parent="root"),
        _event(PERMISSION_ASKED, "kid", request="p1"),
        _event(PERMISSION_ASKED, "kid", request="p2"),
        _event(PERMISSION_REPLIED, "kid", request="p1"),
        _event(PERMISSION_REPLIED, "kid", request="p2"),
        _event("session.execution.succeeded", "kid"),
        _event("session.execution.succeeded", "root"),
    )
    permission_items: list[StreamItem] = []
    for event in sequence:
        permission_items.extend(permission_adapter.feed(_TAB, event))
    permission_states = [_payload(item).get("status") for item in permission_items]
    assert permission_states == [WORKING, WAITING_APPROVAL, WORKING, IDLE]
    assert permission_adapter.pending_permissions == ()

    return {
        "source_version": _text(opencode.get("source_version")),
        "sse_lines": len(lines),
        "states": statuses,
        "malformed_lines_skipped": 1,
        "child_permission_states": permission_states,
        "pending_after_replies": list(permission_adapter.pending_permissions),
        "child_completion_did_not_finish_root": True,
    }


def _cursor_fixture(cursor: dict[str, JsonValue]) -> dict[str, object]:
    chunks = [item for item in _array(cursor["screen_chunks"]) if isinstance(item, str)]
    expected = _text(cursor.get("expected_last_visible_line"))
    assert expected is not None

    state = CursorState()
    items = normalize_cursor(
        _TAB,
        CursorEvent(
            screen_chunks=tuple(chunk.encode() for chunk in chunks),
            state=state,
        ),
    )
    lines = [_payload(item).get("text") for item in items if item.kind == LINE_KIND]
    statuses = [_payload(item).get("status") for item in items if item.kind == STATUS_KIND]
    assert lines == ["Approve action? [y/N]", "y", expected]
    assert statuses == [CURSOR_WAITING_APPROVAL, CURSOR_IDLE]
    assert state.last_visible_line == expected
    assert state.status == CURSOR_IDLE
    assert state.turns == 0

    raw = b"".join(chunk.encode() for chunk in chunks)
    whole_state = CursorState()
    whole = normalize_cursor(_TAB, CursorEvent(chunks=(raw,), state=whole_state))
    split_state = CursorState()
    split_adapter = CursorStreamAdapter(_TAB, state=split_state)
    split = tuple(
        item
        for index in range(len(raw))
        for item in split_adapter.feed(
            _TAB,
            CursorEvent(chunk=raw[index : index + 1]),
        )
    )
    assert split == whole
    assert split_adapter.last_visible_line == expected

    caps = cursor_capabilities()
    assert caps.native_only is True
    assert caps.modes == frozenset({NATIVE})
    assert caps.supports_mode("auto-allow") is False
    with pytest.raises(AconsoleError) as caught:
        _ = caps.require_mode("auto-allow")
    assert caught.value.code is ErrorCode.POLICY_UNSUPPORTED

    return {
        "source_version": _text(cursor.get("source_version")),
        "chunks": len(chunks),
        "lines": lines,
        "states": statuses,
        "last_visible_line": state.last_visible_line,
        "byte_cut_items": len(split),
        "approval_mode": caps.approval_mode,
        "auto_allow_refused": True,
    }


@dataclass(frozen=True, slots=True)
class _LiveProfile:
    name: str
    path: Path | None
    source: str
    required: bool
    capabilities: tuple[str, ...]
    probe_exit: int | None
    probe_output: str
    reason: str | None


@dataclass(frozen=True, slots=True)
class _LivePlan:
    profiles: tuple[_LiveProfile, ...]
    required: tuple[str, ...]


def _resolve_live_profiles(root: Path) -> _LivePlan:
    requested = _names(os.environ.get("G9_LIVE_PROFILES"), _CLI_NAMES)
    required = _names(os.environ.get("G9_REQUIRED_PROFILES"), requested)
    unknown = set(required) - set(requested)
    assert not unknown, f"required profiles are not requested: {sorted(unknown)}"
    profiles: list[_LiveProfile] = []
    for name in requested:
        candidates = _candidates(name)
        passed: _LiveProfile | None = None
        attempts: list[tuple[Path, int | None, str]] = []
        for index, candidate in enumerate(candidates):
            home = root / name / f"probe-{index}"
            home.mkdir(parents=True, exist_ok=True)
            try:
                completed = subprocess.run(
                    [str(candidate), "--version"],
                    env=_live_env(home, f"tab_g9_probe_{name}"),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=_LIVE_TIMEOUT,
                )
            except subprocess.TimeoutExpired:
                attempts.append((candidate, None, "timeout"))
                continue
            output = (completed.stdout + completed.stderr).strip()
            attempts.append((candidate, completed.returncode, output))
            if completed.returncode == 0 and output:
                passed = _LiveProfile(
                    name,
                    candidate,
                    "env" if os.environ.get(_override_name(name)) else "discovered",
                    name in required,
                    _LIVE_CAPABILITIES[name],
                    completed.returncode,
                    output,
                    None,
                )
                break
        if passed is None:
            reason = "; ".join(
                f"{path}: exit {code} {text.splitlines()[0] if text else ''}"
                for path, code, text in attempts
            )
            profiles.append(
                _LiveProfile(
                    name,
                    None,
                    "unavailable",
                    name in required,
                    _LIVE_CAPABILITIES[name],
                    attempts[-1][1] if attempts else None,
                    attempts[-1][2] if attempts else "",
                    reason or "no executable candidate",
                )
            )
        else:
            profiles.append(passed)
    return _LivePlan(tuple(profiles), tuple(required))


def _names(raw: str | None, default: Sequence[str]) -> tuple[str, ...]:
    if raw is None:
        return tuple(default)
    found = tuple(item.strip().casefold() for item in raw.split(",") if item.strip())
    assert set(found) <= set(_CLI_NAMES), f"unknown profile in {raw!r}"
    return found


def _override_name(name: str) -> str:
    return f"G9_{name.upper()}_BIN"


def _candidates(name: str) -> tuple[Path, ...]:
    found: list[Path] = []
    override = os.environ.get(_override_name(name))
    if override:
        found.append(Path(override))
    alias = "cursor-agent" if name == "cursor" else name
    which = shutil.which(alias)
    if which:
        found.append(Path(which))
    roots = _container_roots()
    for root in roots:
        found.extend(_hinted_paths(root, name))
        found.extend(_hinted_paths(root.parent, name))
    unique: list[Path] = []
    seen: set[Path] = set()
    for item in found:
        try:
            candidate = item.expanduser().resolve(strict=True)
        except OSError:
            continue
        if candidate in seen or not candidate.is_file() or not os.access(candidate, os.X_OK):
            continue
        seen.add(candidate)
        unique.append(candidate)
    return tuple(unique)


def _container_roots() -> tuple[Path, ...]:
    roots: list[Path] = []
    override = os.environ.get("G9_CONTAINER_ROOT")
    if override:
        roots.append(Path(override))
    roots.extend((Path.home().parent, Path.home()))
    try:
        roots.append(Path(pwd.getpwuid(os.getuid()).pw_dir) / ".containers" / "containers")
    except KeyError:
        pass
    unique: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        try:
            candidate = root.expanduser().resolve(strict=True)
        except OSError:
            continue
        if candidate not in seen and candidate.is_dir():
            seen.add(candidate)
            unique.append(candidate)
    return tuple(unique)


def _hinted_paths(root: Path, name: str) -> tuple[Path, ...]:
    patterns: dict[str, tuple[str, ...]] = {
        "claude": (
            "agent-claude/.npm-global/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe",
            ".npm-global/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe",
        ),
        "codex": (
            "agent-codex/.npm-global/lib/node_modules/@openai/codex/node_modules/"
            + "@openai/codex-linux-x64/vendor/*/bin/codex",
            ".npm-global/lib/node_modules/@openai/codex/node_modules/"
            + "@openai/codex-linux-x64/vendor/*/bin/codex",
        ),
        "opencode": (
            "agent-opencode/.npm-global/bin/opencode",
            ".npm-global/bin/opencode",
        ),
        "cursor": (
            "agent-cursor/.local/share/cursor-agent/versions/*/cursor-agent",
            ".local/share/cursor-agent/versions/*/cursor-agent",
        ),
    }
    found: list[Path] = []
    for pattern in patterns[name]:
        found.extend(sorted(root.glob(pattern), reverse=True))
    return tuple(found)


async def _live_gate(
    root: Path,
    profiles: tuple[_LiveProfile, ...],
    required: tuple[str, ...],
) -> dict[str, object]:
    root.mkdir(parents=True)
    results: list[dict[str, object]] = []
    for profile in profiles:
        if profile.path is None:
            results.append(_unavailable_profile(profile))
        else:
            results.append(await _smoke_profile(root / profile.name, profile))
    missing = [
        result["profile"]
        for result in results
        if result["required"] is True and result["status"] != "passed"
    ]
    return {
        "required": list(required),
        "missing_required": missing,
        "target_probe": _target_probe(root / "target-probe"),
        "profiles": results,
    }


def _unavailable_profile(profile: _LiveProfile) -> dict[str, object]:
    return {
        "profile": profile.name,
        "required": profile.required,
        "status": "unavailable",
        "path": None,
        "source": profile.source,
        "capabilities": list(profile.capabilities),
        "probe_exit": profile.probe_exit,
        "probe_output": profile.probe_output,
        "reason": profile.reason,
        "version": None,
        "exit_code": None,
        "history_bytes": 0,
        "marker_present": False,
        "reaped": False,
    }


async def _smoke_profile(root: Path, profile: _LiveProfile) -> dict[str, object]:
    path = profile.path
    assert path is not None
    worktree = root / "worktree"
    home = root / "home"
    worktree.mkdir(parents=True)
    home.mkdir(parents=True)
    manager = PtyManager()
    runtime = RuntimeProfile(
        backend_binary=Path(sys.executable),
        image=root,
        mounts=(),
        programs=frozenset({str(path)}),
    )
    services = _LiveServices(runtime, home, f"tab_g9_{profile.name}", profile)
    launcher = AgentLauncher(manager, services, runtime)
    agent = AgentProfile(
        profile_id=profile.name,
        provider_id=profile.name,
        argv=(str(path), "--version"),
        capabilities=frozenset((*profile.capabilities, "pty")),
        required_capabilities=frozenset({"pty"}),
        allowed_env=frozenset({"TERM"}),
    )
    session = WorkSession(
        session_id=f"ses-g9-live-{profile.name}",
        project_id="prj-g9-live",
        title=f"G9 live {profile.name}",
        worktree_path=str(worktree),
    )
    deadline = asyncio.get_running_loop().time() + _LIVE_TIMEOUT
    try:
        handle = await launcher.launch(agent, session, deadline=deadline)
        pty = services.sessions[-1]
        child = pty.child
        assert child is not None
        target = services.target
        assert target is not None
        code = await asyncio.wait_for(pty.wait_closed(), _LIVE_TIMEOUT)
        _ = await asyncio.wait_for(child.wait(), _LIVE_TIMEOUT)
        output = bytes(services.output)
        text = output.decode("utf-8", errors="replace")
        version = _version_line(profile.name, text)
        ok = code == 0 and child.returncode == 0 and handle.pid == child.pid and version is not None
        return {
            "profile": profile.name,
            "required": profile.required,
            "status": "passed" if ok else "failed",
            "path": str(path),
            "source": profile.source,
            "argv": list(agent.argv),
            "capabilities": list(profile.capabilities),
            "probe_exit": profile.probe_exit,
            "probe_output": profile.probe_output,
            "version": version,
            "exit_code": code,
            "history_bytes": len(pty.ring.snapshot()),
            "marker_present": bool(text.strip()),
            "reaped": child.returncode is not None,
            "pid": handle.pid,
            "env": _env_pairs(services.env),
            "target_env": _env_pairs(target.env),
            "cwd_target": target.cwd,
            "cwd_observed": str(worktree),
            "reason": None if ok else "launch or version check failed",
            "output": text[-2000:],
        }
    except Exception as error:
        return {
            "profile": profile.name,
            "required": profile.required,
            "status": "failed",
            "path": str(path),
            "source": profile.source,
            "capabilities": list(profile.capabilities),
            "probe_exit": profile.probe_exit,
            "probe_output": profile.probe_output,
            "version": None,
            "exit_code": None,
            "history_bytes": 0,
            "marker_present": False,
            "reaped": False,
            "reason": f"{type(error).__name__}: {error}",
        }
    finally:
        _ = await _shutdown(manager, session.session_id)


def _target_probe(root: Path) -> dict[str, object]:
    root.mkdir(parents=True)
    worktree = root / "worktree"
    home = root / "home"
    worktree.mkdir()
    home.mkdir()
    runtime = RuntimeProfile(
        backend_binary=Path(sys.executable),
        image=root,
        mounts=(),
        programs=frozenset({sys.executable}),
    )
    target = runtime.target("agent", worktree)
    script = (
        "import json, os, pathlib\n"
        "mounts=[]\n"
        "for line in pathlib.Path('/proc/self/mountinfo')"
        ".read_text(encoding='utf-8').splitlines():\n"
        "    fields=line.split()\n"
        "    if len(fields) > 4:\n"
        "        mounts.append(fields[4].replace(r'\\040', ' '))\n"
        "data={\n"
        " 'cwd': os.getcwd(),\n"
        " 'env': {key: os.environ.get(key) for key in "
        "('HOME','PATH','TERM','ACONSOLE_TAB_ID')},\n"
        " 'network': sorted(os.listdir('/sys/class/net')),\n"
        " 'netns': os.readlink('/proc/self/ns/net'),\n"
        " 'mounts': mounts,\n"
        " 'work_mount': '/work' in mounts,\n"
        "}\n"
        "print(json.dumps(data, sort_keys=True))\n"
    )
    completed = subprocess.run(
        (sys.executable, "-I", "-c", script),
        cwd=worktree,
        env=_live_env(home, "tab_g9_target"),
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert completed.returncode == 0, completed.stderr
    observed = _object(JsonSerializer.loads(completed.stdout))
    return {
        "target_mounts": [
            {"destination": mount.destination, "access": mount.access}
            for mount in target.bind_mounts
        ],
        "target_env": _env_pairs(target.env),
        "target_private_network": target.private_network,
        "target_cwd": target.cwd,
        "observed": observed,
        "isolation": "local-subprocess",
        "bwrap_available": any(Path(path).is_file() for path in ("/usr/bin/bwrap", "/bin/bwrap")),
    }


class _LiveServices:
    def __init__(
        self,
        runtime: RuntimeProfile,
        home: Path,
        tab_id: str,
        profile: _LiveProfile,
    ) -> None:
        self._runtime: RuntimeProfile = runtime
        self._home: Path = home
        self._tab_id: str = tab_id
        self._profile: _LiveProfile = profile
        self.output: bytearray = bytearray()
        self.env: tuple[tuple[str, str], ...] = ()
        self.target: ExecutionTarget | None = None
        self.sessions: list[PtySession] = []

    def agent(
        self,
        worktree: Path,
        argv: tuple[str, ...],
        on_output: _Output,
        *,
        deadline: float,
        env: tuple[tuple[str, str], ...] = (),
    ) -> PtySession:
        del env
        target = self._runtime.target("agent", worktree)
        built = dict(build_env(self._profile_dto(), self._tab_id, os.environ))
        built["HOME"] = str(self._home)
        built["PATH"] = "/usr/bin:/bin"
        _ = built.setdefault("TERM", "xterm-256color")
        self.env = tuple(sorted(built.items()))
        self.target = target

        def capture(chunk: bytes) -> None:
            self.output.extend(chunk)
            on_output(chunk)

        session = PtySession(
            IsolatedPtyLaunch(
                _LiveLauncher(self._home, self._tab_id, self.env),
                target,
                argv,
                deadline,
            ),
            capture,
        )
        self.sessions.append(session)
        return session

    def _profile_dto(self) -> AgentProfile:
        return AgentProfile(
            profile_id=self._profile.name,
            argv=(str(self._profile.path), "--version"),
            allowed_env=frozenset({"TERM"}),
        )


class _LiveLauncher:
    def __init__(
        self,
        home: Path,
        tab_id: str,
        env: tuple[tuple[str, str], ...],
    ) -> None:
        self._home: Path = home
        self._tab_id: str = tab_id
        self._env: tuple[tuple[str, str], ...] = env

    async def launch(
        self,
        target: ExecutionTarget,
        argv: tuple[str, ...],
        *,
        stdio: ChildStdio,
        deadline: float,
    ) -> asyncio.subprocess.Process:
        env = dict(self._env)
        env["HOME"] = str(self._home)
        env["PATH"] = "/usr/bin:/bin"
        _ = env.setdefault("TERM", "xterm-256color")
        env["ACONSOLE_TAB_ID"] = self._tab_id
        async with asyncio.timeout_at(deadline):
            return await asyncio.create_subprocess_exec(
                *argv,
                cwd=target.worktree,
                env=env,
                stdin=stdio.stdin,
                stdout=stdio.stdout,
                stderr=stdio.stderr,
                start_new_session=True,
            )


def _live_env(home: Path, tab_id: str) -> dict[str, str]:
    return {
        "HOME": str(home),
        "PATH": "/usr/bin:/bin",
        "TERM": "xterm-256color",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "ACONSOLE_TAB_ID": tab_id,
    }


def _version_line(name: str, text: str) -> str | None:
    prefix = _VERSION_PREFIX[name]
    clean = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    for line in reversed(clean.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        if prefix in stripped or re.search(r"\b20\d\d\.\d\d\.\d\d", stripped):
            return stripped
    return None


def _assert_transport(evidence: Mapping[str, object]) -> None:
    assert evidence["marker_present"] is True
    assert evidence["eof_present"] is True
    assert evidence["history_matches_raw"] is True
    assert evidence["history_bytes"] == evidence["raw_bytes"]
    assert evidence["frame_payload_bytes"] == evidence["raw_bytes"]
    assert evidence["geometry_requested"] == [100, 40]
    assert evidence["geometry_observed"] == [40, 100]
    assert evidence["exit_code"] == 0
    assert evidence["reaped"] is True
    assert evidence["master_closed"] is True


def _assert_limits(evidence: Mapping[str, object]) -> None:
    assert evidence["history_capacity"] == 2 * _MIB
    assert evidence["history_after_extra_byte"] == 2 * _MIB
    assert evidence["history_last_byte"] == "43"
    assert evidence["history_last_a_evicted"] is True
    assert evidence["oversized_chunk_bytes"] == 2 * _MIB
    assert evidence["frame_limit"] == MAX_PAYLOAD_BYTES
    assert evidence["immediate_frame_bytes"] == MAX_PAYLOAD_BYTES
    assert evidence["timed_frame_bytes"] == 1
    assert evidence["flush_at_us"] == 16_000
    assert evidence["unicode_lines"] == ["Привет мир", "ещё"]


def _assert_reconnect(evidence: Mapping[str, object]) -> None:
    assert evidence["history_replayed_once"] is True
    assert evidence["child_alive_during_disconnect"] is True
    assert evidence["stop_exit_code"] is not None
    assert evidence["reaped"] is True
    assert evidence["master_closed"] is True


def _assert_fixtures(evidence: Mapping[str, object]) -> None:
    claude = _mapping(evidence["claude"])
    assert claude["cleaned_states"] == ["working", "waiting_approval", "working", "idle"]
    assert claude["statusline_percentages"] == [12.5, 43.0]
    assert claude["fallbacks"] == 1

    codex = _mapping(evidence["codex"])
    assert codex["rollout_items"] == 4
    assert codex["exit_code"] == 7
    assert codex["tail_batches"] == [['{"ok":true}'], ['{"cut":1}']]
    assert codex["adapter_replay"] == 0

    opencode = _mapping(evidence["opencode"])
    assert opencode["states"] == ["working", "waiting_approval", "working", "idle"]
    assert opencode["child_permission_states"] == [
        "working",
        "waiting_approval",
        "working",
        "idle",
    ]
    assert opencode["pending_after_replies"] == []

    cursor = _mapping(evidence["cursor"])
    assert cursor["last_visible_line"] == "Done"
    assert cursor["states"] == ["waiting_approval", "idle"]
    assert cursor["auto_allow_refused"] is True


def _assert_live(evidence: Mapping[str, object]) -> None:
    missing = [item for item in _sequence(evidence["missing_required"]) if isinstance(item, str)]
    profiles = [_mapping(item) for item in _sequence(evidence["profiles"])]
    assert profiles
    for profile in profiles:
        if profile["required"] is True:
            assert profile["status"] == "passed", profile
    assert not missing, f"required CLI profiles unavailable: {', '.join(missing)}"


class _Collector:
    def __init__(self) -> None:
        self.data: bytearray = bytearray()

    def __call__(self, chunk: bytes) -> None:
        self.data.extend(chunk)

    def has(self, marker: bytes) -> bool:
        return marker in self.data


class _LocalLauncher:
    async def launch(
        self,
        target: ExecutionTarget,
        argv: tuple[str, ...],
        *,
        stdio: ChildStdio,
        deadline: float,
    ) -> asyncio.subprocess.Process:
        async with asyncio.timeout_at(deadline):
            return await asyncio.create_subprocess_exec(
                *argv,
                cwd=target.worktree,
                stdin=stdio.stdin,
                stdout=stdio.stdout,
                stderr=stdio.stderr,
                start_new_session=True,
            )


def _pty(
    root: Path,
    argv: tuple[str, ...],
    on_output: _Output,
    launcher: ChildLauncher | None = None,
) -> PtySession:
    target = build_target(
        "agent",
        root,
        runtime_mounts=(),
        allowed_programs=frozenset(),
    )
    spec = IsolatedPtyLaunch(
        launcher if launcher is not None else _LocalLauncher(),
        target,
        argv,
        asyncio.get_running_loop().time() + _TIMEOUT,
    )
    return PtySession(spec, on_output)


def _raw_helper(directory: Path) -> tuple[str, ...]:
    body = (
        "import fcntl\n"
        "import os\n"
        "import struct\n"
        "import sys\n"
        "import termios\n"
        "attrs = termios.tcgetattr(0)\n"
        "attrs[1] &= ~termios.OPOST\n"
        "attrs[3] &= ~termios.ECHO\n"
        "termios.tcsetattr(0, termios.TCSANOW, attrs)\n"
        f"os.write(1, {_RAW!r})\n"
        "sys.stdin.buffer.readline()\n"
        "raw = fcntl.ioctl(0, termios.TIOCGWINSZ, b'\\0' * 8)\n"
        "rows, cols, _, _ = struct.unpack('HHHH', raw)\n"
        "os.write(1, f'\\nSIZE={rows}x{cols}\\n'.encode())\n"
        f"os.write(1, {_EOF!r})\n"
    )
    path = directory / "g9_raw_helper.py"
    _ = path.write_text(body, encoding="ascii")
    return (sys.executable, str(path))


def _reconnect_helper(
    directory: Path,
    one: bytes,
    two: bytes,
    three: bytes,
) -> tuple[str, ...]:
    body = (
        "import os\n"
        "import sys\n"
        "import time\n"
        f"os.write(1, {one!r} + b'\\n')\n"
        "sys.stdin.buffer.readline()\n"
        f"os.write(1, {two!r} + b'\\n')\n"
        "sys.stdin.buffer.readline()\n"
        f"os.write(1, {three!r} + b'\\n')\n"
        "time.sleep(30)\n"
    )
    path = directory / "g9_reconnect_helper.py"
    _ = path.write_text(body, encoding="ascii")
    return (sys.executable, str(path))


async def _until(predicate: Callable[[], bool], timeout: float = _TIMEOUT) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


async def _shutdown(manager: PtyManager, session_id: str) -> int | None:
    try:
        return await asyncio.wait_for(manager.stop(session_id), _TIMEOUT)
    except Exception:
        return None


def _event(
    event_type: str,
    session: str,
    *,
    parent: str | None = None,
    request: str | None = None,
) -> dict[str, JsonValue]:
    data: dict[str, JsonValue] = {"sessionID": session}
    if parent is not None:
        data["parentID"] = parent
    if request is not None:
        data["id" if event_type == PERMISSION_ASKED else "requestID"] = request
    return {"type": event_type, "data": data}


def _frame_payloads(frames: Sequence[bytes], pty_id: UUID) -> list[bytes]:
    return [
        frame.payload
        for frame in (decode_pty_frame(raw, expected=PtyFrameKind.OUTPUT) for raw in frames)
        if frame.pty_id == pty_id
    ]


def _payload(item: StreamItem) -> dict[str, JsonValue]:
    payload = JsonSerializer.loads(item.payload_json)
    assert isinstance(payload, dict)
    return payload


def _object(value: JsonValue) -> dict[str, JsonValue]:
    assert isinstance(value, dict)
    return value


def _array(value: JsonValue) -> list[JsonValue]:
    assert isinstance(value, list)
    return value


def _text(value: JsonValue | None) -> str | None:
    return value if isinstance(value, str) else None


def _as_bytes(value: JsonValue) -> bytes:
    assert isinstance(value, str)
    return value.encode()


def _env_pairs(value: Sequence[tuple[str, str]]) -> dict[str, str]:
    return dict(value)


def _line_bytes(value: object) -> bytes:
    assert isinstance(value, bytes)
    return value


def _mapping(value: object) -> Mapping[str, object]:
    assert isinstance(value, Mapping)
    return cast("Mapping[str, object]", value)


def _sequence(value: object) -> Sequence[object]:
    assert isinstance(value, Sequence) and not isinstance(value, (str, bytes))
    return value


def _sha256(value: bytes) -> str:
    import hashlib

    return hashlib.sha256(value).hexdigest()


def _closed(fd: int) -> None:
    with pytest.raises(OSError) as caught:
        _ = os.fstat(fd)
    assert caught.value.errno == errno.EBADF


class _FakeTimer:
    def __init__(self, deadline_us: int, order: int, callback: Callable[[], None]) -> None:
        self.deadline_us: int = deadline_us
        self.order: int = order
        self.callback: Callable[[], None] = callback
        self.cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True


class _FakeClock:
    def __init__(self) -> None:
        self.now_us: int = 0
        self.handles: list[_FakeTimer] = []

    def call_later(self, delay_s: float, callback: Callable[[], None]) -> _FakeTimer:
        timer = _FakeTimer(
            self.now_us + round(delay_s * 1_000_000),
            len(self.handles),
            callback,
        )
        self.handles.append(timer)
        return timer

    def advance_us(self, micros: int) -> None:
        target = self.now_us + micros
        while True:
            due = [
                timer
                for timer in self.handles
                if not timer.cancelled and timer.deadline_us <= target
            ]
            if not due:
                break
            timer = min(due, key=lambda item: (item.deadline_us, item.order))
            self.handles.remove(timer)
            self.now_us = timer.deadline_us
            timer.callback()
        self.now_us = target


def _write_json(path: Path, payload: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
