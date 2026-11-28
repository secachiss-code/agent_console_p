"""T08: advertise the approved MCP matrix for each session mode."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from contracts.mcp_catalog import McpCatalog
from contracts.mcp_dto import McpToolSpec
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from presentation.mcp.mode_catalog import ModeCatalog

_LIMIT = 6144
_NARROW = ("concept", "plan", "debug", "dialog")
_APPROVED: dict[str, tuple[str, ...]] = {
    "concept": (
        "code_read",
        "code_find",
        "concept_save",
        "research_query",
        "research_status",
    ),
    "plan": (
        "code_read",
        "code_find",
        "research_query",
        "plan_save",
        "plan_ready",
        "plan_get",
    ),
    "execute": (
        "code_read",
        "code_find",
        "plan_ready",
        "plan_get",
        "node_claim",
        "step_begin",
        "step_submit",
        "step_reset",
        "gate_blast",
        "node_escalate",
        "code_lint",
        "session_handover",
    ),
    "debug": (
        "code_read",
        "code_find",
        "code_lint",
        "ci_run",
        "review_diff",
        "code_profile",
    ),
    "dialog": (
        "code_read",
        "code_find",
        "session_handover",
    ),
}


@dataclass(frozen=True, slots=True)
class _ExecuteSession:
    mode: str


@pytest.mark.parametrize("mode", McpCatalog.MODES)
def test_mode_catalog_matches_the_approved_matrix(mode: str) -> None:
    catalog = ModeCatalog()
    encoded = catalog.encoded(mode)
    selected = tuple(tool for tool in McpCatalog.TOOLS if mode in tool.modes)

    assert isinstance(encoded, bytes)
    assert len(encoded) <= _LIMIT
    assert catalog.encoded_size(mode) == len(encoded)
    assert encoded == McpCatalog.encode(McpCatalog.document(selected, (mode,)))

    document = _object(JsonSerializer.loads(encoded.decode("utf-8")), "catalog")
    assert _strings(_array(document["modes"], "modes")) == [mode]
    tools = _objects(_array(document["tools"], "tools"))
    names = tuple(_text(tool["name"], "name") for tool in tools)
    assert names == _APPROVED[mode]
    assert len(names) == len(set(names))
    assert names == catalog.for_mode(mode)
    if mode == "execute":
        assert len(names) == 12
        assert "ci_run" not in names
        assert "review_diff" not in names
        assert "session_handover" in names

    specs = {tool.name: tool for tool in McpCatalog.TOOLS}
    schemas = catalog.schemas(mode)
    assert len(schemas) == len(tools)
    for tool, schema in zip(tools, schemas, strict=True):
        name = _text(tool["name"], "name")
        spec = specs[name]
        assert mode in spec.modes
        _assert_schema(tool, spec)
        assert schema == _object(tool["inputSchema"], "inputSchema")
        assert schema["additionalProperties"] is False
        assert schema["required"] == list(spec.required)


def test_execute_session_serializes_twelve_names() -> None:
    session = _ExecuteSession(mode="execute")
    catalog = ModeCatalog()
    names = catalog.for_session(session)
    encoded = catalog.encoded(session.mode)

    assert names == _APPROVED["execute"]
    assert len(names) == 12
    assert len(names) == len(set(names))
    assert len(encoded) <= _LIMIT
    assert catalog.encoded_size(session.mode) == len(encoded)


@pytest.mark.parametrize("mode", _NARROW)
def test_narrow_mode_omits_tools_without_permission(mode: str) -> None:
    visible = ModeCatalog().for_mode(mode)

    assert "node_claim" not in visible
    assert "code_read" in visible
    for tool in McpCatalog.TOOLS:
        if mode in tool.modes:
            assert tool.name in visible
        else:
            assert tool.name not in visible
    if mode == "dialog":
        assert "code_lint" not in visible
        assert "ci_run" not in visible
        assert "review_diff" not in visible
        assert "step_begin" not in visible


def _assert_schema(tool: dict[str, JsonValue], spec: McpToolSpec) -> None:
    schema = _object(tool["inputSchema"], "inputSchema")
    assert schema["additionalProperties"] is False
    assert schema["type"] == "object"
    assert _strings(_array(schema["required"], "required")) == list(spec.required)
    properties = _object(schema["properties"], "properties")
    assert set(properties) == set(spec.required)
    for key in spec.required:
        field = _object(properties[key], key)
        assert field == {"type": "string"}


def _object(value: JsonValue, label: str) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise AssertionError(label)
    return value


def _array(value: JsonValue, label: str) -> list[JsonValue]:
    if not isinstance(value, list):
        raise AssertionError(label)
    return value


def _objects(values: list[JsonValue]) -> list[dict[str, JsonValue]]:
    return [_object(value, "tool") for value in values]


def _text(value: JsonValue, label: str) -> str:
    if not isinstance(value, str):
        raise AssertionError(label)
    return value


def _strings(values: list[JsonValue]) -> list[str]:
    return [_text(value, "item") for value in values]
