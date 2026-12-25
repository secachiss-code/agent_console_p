from __future__ import annotations

from pathlib import Path

import msgspec
import pytest

from contracts.agent_kind_enum import AgentKind
from contracts.lean_schema import LeanSchema
from contracts.mcp_catalog import McpCatalog
from contracts.rpc_catalog import RpcCatalog
from contracts.snapshot_dto import AppSnapshot, NodeSnapshot, SessionSnapshot
from gen_ts_contracts import main as generate_contracts

_UI = (
    Path(__file__).resolve().parents[3]
    / "src"
    / "presentation"
    / "client"
    / "src"
    / "contracts"
)


def test_live_catalog_has_no_dead_methods() -> None:
    RpcCatalog.assert_clean()
    assert len(RpcCatalog.LIVE) == 103
    assert "GROK" not in AgentKind.__members__
    assert "grok" not in {kind.value for kind in AgentKind}
    generated = (_UI / "catalog.ts").read_text(encoding="utf-8")
    for dead in (*RpcCatalog.DEAD, *RpcCatalog.DEAD_EVENTS):
        assert dead not in generated


def test_mcp_lean_schema_stays_under_six_kib() -> None:
    assert McpCatalog.encoded_size() <= 6 * 1024
    assert LeanSchema.encoded_size() > 0
    names = {tool.name for tool in McpCatalog.TOOLS}
    assert "node_claim" in names
    assert "code_profile" in names


def test_snapshot_roundtrip() -> None:
    snapshot = AppSnapshot(
        seq=3,
        sessions=(
            SessionSnapshot(session_id="ses", project_id="prj", title="demo", status="active"),
        ),
        nodes=(NodeSnapshot(node_id="nod", node_key="leaf", status="pending", fence=0),),
    )
    encoded = msgspec.json.encode(snapshot)
    decoded = msgspec.json.decode(encoded, type=AppSnapshot)
    assert decoded.seq == 3
    assert decoded.sessions[0].writer_tab_id is None


@pytest.mark.thread_unsafe
def test_generator_is_idempotent() -> None:
    before = {path.name: path.read_text(encoding="utf-8") for path in sorted(_UI.glob("*.ts"))}
    generate_contracts()
    after = {path.name: path.read_text(encoding="utf-8") for path in sorted(_UI.glob("*.ts"))}
    assert before == after
    assert "app.snapshot" in after["catalog.ts"]


def test_web_protocol_is_one_for_daemon_page_and_companion() -> None:
    """An extension of another protocol gets no work; the numbers must move together."""
    from pathlib import Path

    from contracts.web_queue_dto import WEB_PROTOCOL

    messages = Path(__file__).parents[3] / "src/presentation/client/companion/messages.ts"
    assert f"export const PROTOCOL = {WEB_PROTOCOL};" in messages.read_text(encoding="utf-8")
