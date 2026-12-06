"""T12: bind every visible Lean MCP tool to exactly one checked use case.

The test installs the real catalog into a fresh router for each mode with one
spy per catalog name plus an unknown name. Every advertised name must call its
own spy once; a hidden name, an unknown name, a foreign project, and a path
outside the confirmed scope must not call any spy. The table itself is checked
against the catalog so an extra registration cannot hide between modes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from contracts.mcp_catalog import McpCatalog
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.mcp.mode_catalog import ModeCatalog
from presentation.mcp.tool_bindings import (
    MCP_BINDINGS,
    MCP_TOOL_BINDINGS,
    MCP_TOOL_NAMES,
    TOOL_BINDINGS,
    McpBindingError,
    McpBindingRegistry,
    checked_command_adapter,
    register_mcp,
    validate_mcp,
)
from presentation.mcp.tool_protocol import ConfirmedCall
from presentation.mcp.tool_router import ToolRouter

_PROJECT = "prj_t12"
_OTHER_PROJECT = "prj_t12_other"
_ROOT = "/tmp/opencode/t12-project"
_SCOPE = ("src/allowed",)
_INSIDE = "src/allowed/note.txt"
_OUTSIDE = "src/secret/note.txt"


@dataclass(frozen=True, slots=True)
class _Session:
    mode: str
    project_id: str = _PROJECT
    root: str = _ROOT
    scope: tuple[str, ...] = _SCOPE


@dataclass(frozen=True, slots=True)
class _Result:
    name: str
    arguments: tuple[tuple[str, str], ...]


@dataclass(slots=True)
class _Spy:
    calls: list[ConfirmedCall] = field(default_factory=list)

    def __call__(self, confirmed: ConfirmedCall) -> _Result:
        self.calls.append(confirmed)
        return _Result(confirmed.name, tuple(sorted(confirmed.arguments.items())))


class _Search:
    """A small application-style use case with named parameters."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def search(self, principal: object, query: str) -> _Result:
        project_id = getattr(principal, "project_id", "")
        self.calls.append((project_id, query))
        return _Result("search", (("query", query),))


def _arguments(tool_name: str) -> dict[str, str]:
    values = {
        "code_read": {"path": _INSIDE},
        "code_find": {"query": "needle"},
        "concept_save": {"slug": "concept-a", "body": "body"},
        "research_query": {"prompt": "question"},
        "research_status": {"query_id": "query-1"},
        "plan_save": {"plan_id": "pln_t12"},
        "plan_ready": {"plan_id": "pln_t12"},
        "plan_get": {"plan_id": "pln_t12"},
        "node_claim": {"node_id": "nod_t12"},
        "step_begin": {"node_id": "nod_t12"},
        "step_submit": {"node_id": "nod_t12", "delta_sha256": "d" * 64},
        "step_reset": {"node_id": "nod_t12"},
        "gate_blast": {"node_id": "nod_t12"},
        "node_escalate": {"node_id": "nod_t12"},
        "code_lint": {"node_id": "nod_t12"},
        "ci_run": {"node_id": "nod_t12"},
        "review_diff": {"node_id": "nod_t12"},
        "session_handover": {"session_id": "ses_t12", "tab_id": "tab_t12_next"},
        "code_profile": {"node_id": "nod_t12"},
    }
    return dict(values[tool_name])


def _spies() -> dict[str, _Spy]:
    return {name: _Spy() for name in (*MCP_TOOL_NAMES, "not_a_tool")}


def _registry(
    spies: dict[str, _Spy] | None = None,
    *,
    project_id: str | None = _PROJECT,
) -> McpBindingRegistry:
    return McpBindingRegistry(
        _spies() if spies is None else spies,
        router=ToolRouter(),
        project_id=project_id,
    )


_VISIBLE = tuple(
    (mode, name)
    for mode in McpCatalog.MODES
    for name in ModeCatalog().for_mode(mode)
)


def test_binding_table_is_the_catalog_once() -> None:
    assert len(MCP_TOOL_BINDINGS) == len(MCP_CATALOG := McpCatalog.TOOLS) == 19
    assert TOOL_BINDINGS == MCP_TOOL_BINDINGS
    assert MCP_TOOL_NAMES == tuple(tool.name for tool in MCP_CATALOG)
    assert tuple(MCP_BINDINGS) == MCP_TOOL_NAMES
    assert len(set(MCP_TOOL_NAMES)) == len(MCP_TOOL_NAMES)
    for row, tool in zip(MCP_TOOL_BINDINGS, MCP_CATALOG, strict=True):
        assert row.name == tool.name
        assert row.modes == tool.modes
        assert row.required == tool.required
        assert len(row.keys) == len(set(row.keys))


@pytest.mark.parametrize("mode", McpCatalog.MODES)
def test_each_mode_registers_exactly_the_advertised_names(mode: str) -> None:
    spies = _spies()
    registry = _registry(spies)

    register_mcp(registry, mode)

    visible = ModeCatalog().for_mode(mode)
    assert registry.methods == visible
    assert registry.names == visible
    assert "not_a_tool" not in registry.methods
    hidden = tuple(tool.name for tool in McpCatalog.TOOLS if mode not in tool.modes)
    assert all(name not in registry.methods for name in hidden)
    assert validate_mcp(registry, mode) == visible
    assert validate_mcp(registry.router, mode) == visible


@pytest.mark.parametrize(
    ("mode", "name"),
    _VISIBLE,
    ids=[f"{mode}:{name}" for mode, name in _VISIBLE],
)
def test_each_visible_tool_calls_exactly_one_spy(mode: str, name: str) -> None:
    spies = _spies()
    registry = _registry(spies)
    register_mcp(registry, mode)
    session = _Session(mode)
    arguments = _arguments(name)

    result = registry.call(session, name, arguments)

    assert result == _Result(name, tuple(sorted(arguments.items())))
    assert len(spies[name].calls) == 1
    confirmed = spies[name].calls[0]
    assert confirmed.name == name
    assert confirmed.project_id == _PROJECT
    assert confirmed.mode == mode
    assert confirmed.arguments == arguments
    assert all(not spy.calls for tool, spy in spies.items() if tool != name)


def test_hidden_and_unknown_names_never_reach_a_spy() -> None:
    spies = _spies()
    registry = _registry(spies)
    register_mcp(registry, "execute")
    session = _Session("execute")

    hidden = _refuse(registry, session, "concept_save", {"slug": "s", "body": "b"})
    unknown = _refuse(registry, session, "not_a_tool", {"node_id": "nod_t12"})

    assert hidden.code == unknown.code == ErrorCode.METHOD_NOT_FOUND
    assert hidden.category == unknown.category == ErrorCategory.VALIDATION
    assert hidden.details["check"] == unknown.details["check"] == "visibility"
    assert all(not spy.calls for spy in spies.values())


def test_foreign_project_and_outside_scope_stop_before_the_spy(tmp_path: Path) -> None:
    spies = _spies()
    registry = _registry(spies)
    register_mcp(registry, "execute")

    foreign = _refuse(
        registry,
        _Session("execute", project_id=_OTHER_PROJECT),
        "gate_blast",
        {"node_id": "nod_t12"},
    )
    outside = _refuse(
        registry,
        _Session("execute", root=str(tmp_path), scope=("src/secret",)),
        "code_read",
        {"path": _INSIDE},
    )

    assert foreign.code == ErrorCode.INGEST_UNAUTHORIZED
    assert foreign.category == ErrorCategory.SECURITY
    assert foreign.details["check"] == "project"
    assert outside.code == ErrorCode.SCOPE_VIOLATION
    assert outside.category == ErrorCategory.DOMAIN
    assert outside.details["check"] == "scope"
    assert all(not spy.calls for spy in spies.values())

    owned = registry.call(
        _Session("execute", root=str(tmp_path)),
        "code_read",
        {"path": _INSIDE},
    )
    assert owned == _Result("code_read", (("path", _INSIDE),))
    assert len(spies["code_read"].calls) == 1


def test_wrong_arguments_stop_before_the_spy() -> None:
    spies = _spies()
    registry = _registry(spies)
    register_mcp(registry, "execute")
    session = _Session("execute")

    missing = _refuse(registry, session, "gate_blast", {})
    extra = _refuse(
        registry,
        session,
        "gate_blast",
        {"node_id": "nod_t12", "path": _INSIDE},
    )

    assert missing.code == extra.code == ErrorCode.INVALID_PARAMS
    assert missing.details["check"] == extra.details["check"] == "arguments"
    assert all(not spy.calls for spy in spies.values())


def test_missing_handler_leaves_the_router_unchanged() -> None:
    spies = _spies()
    del spies["step_begin"]
    router = ToolRouter()
    registry = McpBindingRegistry(spies, router=router, project_id=_PROJECT)

    with pytest.raises(McpBindingError, match="step_begin"):
        register_mcp(registry, "execute")

    assert router.methods == ()
    assert all(not spy.calls for spy in spies.values())


def test_application_use_case_receives_named_arguments() -> None:
    use_case = _Search()
    router = ToolRouter()
    router.register(
        "code_find",
        checked_command_adapter("code_find", use_case, project_id=_PROJECT),
    )

    result = router.call(_Session("execute"), "code_find", {"query": "needle"})

    assert result == _Result("search", (("query", "needle"),))
    assert use_case.calls == [(_PROJECT, "needle")]


def _refuse(
    registry: McpBindingRegistry,
    session: _Session,
    name: str,
    arguments: object,
) -> AconsoleError:
    with pytest.raises(AconsoleError) as caught:
        _ = registry.call(session, name, arguments)
    return caught.value
