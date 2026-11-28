"""T09: refuse hidden MCP tools, then arguments, then scope, then dispatch."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.mcp.mode_catalog import ModeCatalog
from presentation.mcp.tool_protocol import ConfirmedCall
from presentation.mcp.tool_router import ToolRouter

_PROJECT = "prj_dialog"
_ALLOWED = "allowed-text"
_SECRET = "secret-text"
_OUTSIDE_ROOT = "outside-root"


@dataclass(frozen=True, slots=True)
class _Session:
    mode: str
    project_id: str
    root: str
    scope: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Tree:
    session: _Session
    inside: str
    outside: str
    escaped: str
    outside_root: Path


class _Claim:
    def __init__(self) -> None:
        self.writes: list[ConfirmedCall] = []

    def __call__(self, confirmed: ConfirmedCall) -> str:
        self.writes.append(confirmed)
        return "claimed"


class _Reader:
    def __init__(self) -> None:
        self.reads: list[ConfirmedCall] = []

    def __call__(self, confirmed: ConfirmedCall) -> str:
        self.reads.append(confirmed)
        relative = confirmed.path
        if relative is None:
            raise AssertionError("code_read path")
        return (Path(confirmed.root) / relative).read_text(encoding="utf-8")


def test_dialog_matrix_hides_node_claim_and_shows_code_read() -> None:
    dialog = ModeCatalog().for_mode("dialog")
    execute = ModeCatalog().for_mode("execute")

    assert "code_read" in dialog
    assert "node_claim" not in dialog
    assert len(execute) == 12
    assert len(execute) == len(set(execute))


def test_dialog_rejects_claim_and_outside_read_with_different_codes(tmp_path: Path) -> None:
    tree = _tree(tmp_path)
    claim = _Claim()
    reader = _Reader()
    router = _router(claim, reader)
    secret = (Path(tree.session.root) / tree.outside).read_bytes()

    hidden = _refuse(router, tree.session, "node_claim", {"node_id": "nod_1"})
    blocked = _refuse(router, tree.session, "code_read", {"path": tree.outside})

    assert hidden.code == ErrorCode.METHOD_NOT_FOUND
    assert hidden.category == ErrorCategory.VALIDATION
    assert hidden.details["check"] == "visibility"
    assert blocked.code == ErrorCode.SCOPE_VIOLATION
    assert blocked.category == ErrorCategory.DOMAIN
    assert blocked.details["check"] == "scope"
    assert hidden.code != blocked.code
    assert tree.session.project_id in blocked.message
    assert tree.outside in blocked.message
    assert _SECRET not in _rendered(blocked)
    assert claim.writes == []
    assert reader.reads == []
    assert (Path(tree.session.root) / tree.outside).read_bytes() == secret


def test_normalized_path_outside_scope_does_not_read(tmp_path: Path) -> None:
    tree = _tree(tmp_path)
    reader = _Reader()
    router = _router(_Claim(), reader)

    blocked = _refuse(router, tree.session, "code_read", {"path": tree.escaped})
    escaped_root = _refuse(router, tree.session, "code_read", {"path": str(tree.outside_root)})

    assert blocked.code == ErrorCode.SCOPE_VIOLATION
    assert blocked.details["check"] == "scope"
    assert tree.outside in blocked.message
    assert ".." not in blocked.message
    assert escaped_root.code == ErrorCode.SCOPE_VIOLATION
    assert escaped_root.details["check"] == "scope"
    assert _OUTSIDE_ROOT not in _rendered(escaped_root)
    assert reader.reads == []


def test_dialog_code_read_inside_scope_dispatches_once(tmp_path: Path) -> None:
    tree = _tree(tmp_path)
    claim = _Claim()
    reader = _Reader()
    router = _router(claim, reader)

    admitted = router.call(tree.session, "code_read", {"path": "src/allowed/./note.txt"})

    assert admitted == _ALLOWED
    assert len(reader.reads) == 1
    confirmed = reader.reads[0]
    assert confirmed.project_id == tree.session.project_id
    assert confirmed.mode == "dialog"
    assert confirmed.root == tree.session.root
    assert confirmed.scope == tree.session.scope
    assert confirmed.name == "code_read"
    assert confirmed.path == tree.inside
    assert confirmed.arguments == {"path": tree.inside}
    assert claim.writes == []


def test_execute_session_dispatches_visible_node_claim_once(tmp_path: Path) -> None:
    tree = _tree(tmp_path, mode="execute")
    claim = _Claim()
    reader = _Reader()
    router = _router(claim, reader)

    admitted = router.call(tree.session, "node_claim", {"node_id": "nod_1"})

    assert admitted == "claimed"
    assert len(claim.writes) == 1
    confirmed = claim.writes[0]
    assert confirmed.project_id == _PROJECT
    assert confirmed.mode == "execute"
    assert confirmed.path is None
    assert confirmed.arguments == {"node_id": "nod_1"}
    assert reader.reads == []


def test_guard_order_is_visibility_arguments_scope_dispatch(tmp_path: Path) -> None:
    tree = _tree(tmp_path)
    claim = _Claim()
    reader = _Reader()
    router = _router(claim, reader)

    hidden = _refuse(router, tree.session, "node_claim", {"node_id": 1, "path": tree.outside})
    invalid = _refuse(
        router,
        tree.session,
        "code_read",
        {"path": tree.outside, "mode": "execute"},
    )
    blocked = _refuse(router, tree.session, "code_read", {"path": tree.outside})

    assert hidden.code == ErrorCode.METHOD_NOT_FOUND
    assert hidden.details["check"] == "visibility"
    assert invalid.code == ErrorCode.INVALID_PARAMS
    assert invalid.details["check"] == "arguments"
    assert blocked.code == ErrorCode.SCOPE_VIOLATION
    assert blocked.details["check"] == "scope"
    assert claim.writes == []
    assert reader.reads == []

    admitted = router.call(tree.session, "code_read", {"path": tree.inside})

    assert admitted == _ALLOWED
    assert len(reader.reads) == 1
    assert reader.reads[0].project_id == tree.session.project_id
    assert reader.reads[0].path == tree.inside
    assert claim.writes == []


def test_hidden_name_matches_unknown_name(tmp_path: Path) -> None:
    tree = _tree(tmp_path)
    router = _router(_Claim(), _Reader())

    hidden = _refuse(router, tree.session, "node_claim", {"node_id": "nod_1"})
    unknown = _refuse(router, tree.session, "not_a_tool", {"node_id": "nod_1"})

    assert hidden.code == unknown.code == ErrorCode.METHOD_NOT_FOUND
    assert hidden.category == unknown.category == ErrorCategory.VALIDATION
    assert hidden.hint == unknown.hint
    assert hidden.details == unknown.details == {"check": "visibility"}
    assert hidden.message == "MCP tool 'node_claim' not found"
    assert unknown.message == "MCP tool 'not_a_tool' not found"
    rendered = _rendered(hidden)
    assert "dialog" not in rendered
    assert "execute" not in rendered
    assert "forbidden" not in rendered


def _router(claim: _Claim, reader: _Reader) -> ToolRouter:
    router = ToolRouter()
    router.register("node_claim", claim)
    router.register("code_read", reader)
    return router


def _refuse(router: ToolRouter, session: _Session, name: str, arguments: object) -> AconsoleError:
    with pytest.raises(AconsoleError) as caught:
        _ = router.call(session, name, arguments)
    return caught.value


def _tree(tmp_path: Path, mode: str = "dialog") -> _Tree:
    root = tmp_path / "project"
    allowed = root / "src" / "allowed"
    secret = root / "src" / "secret"
    allowed.mkdir(parents=True)
    secret.mkdir(parents=True)
    _ = (allowed / "note.txt").write_text(_ALLOWED, encoding="utf-8")
    _ = (secret / "note.txt").write_text(_SECRET, encoding="utf-8")
    outside_root = tmp_path / "outside.txt"
    _ = outside_root.write_text(_OUTSIDE_ROOT, encoding="utf-8")
    session = _Session(mode, _PROJECT, str(root), ("src/allowed",))
    return _Tree(
        session,
        "src/allowed/note.txt",
        "src/secret/note.txt",
        "src/allowed/../secret/note.txt",
        outside_root,
    )


def _rendered(error: AconsoleError) -> str:
    return " ".join(
        (
            str(error),
            error.message,
            error.hint or "",
            " ".join(str(item) for item in error.details.values()),
        )
    )
