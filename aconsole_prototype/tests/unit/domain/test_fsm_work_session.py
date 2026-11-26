from __future__ import annotations

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus


def _session() -> WorkSession:
    return WorkSession("ses_1", "prj_1", "demo", "/work/demo")


def test_single_writer_and_handoff() -> None:
    session = _session()
    session.acquire_writer("tab_a")
    with pytest.raises(AconsoleError) as caught:
        session.acquire_writer("tab_b")
    assert caught.value.code == ErrorCode.WORKTREE_BUSY
    assert session.handoff_writer("tab_b") == "tab_a"
    session.release_writer("tab_b")
    assert session.writer_tab_id is None


def test_removed_worktree_cannot_be_restored() -> None:
    session = _session()
    session.archive(workspace_removed=True)
    assert session.status == SessionStatus.ARCHIVED
    with pytest.raises(AconsoleError) as caught:
        session.restore()
    assert caught.value.code == ErrorCode.NODE_TRANSITION_INVALID


def test_stale_integrate_preview() -> None:
    with pytest.raises(AconsoleError) as caught:
        WorkSession.assert_integration_fresh("a", "b", "a", "c")
    assert caught.value.code == ErrorCode.MERGE_PREVIEW_STALE
    WorkSession.assert_integration_fresh("a", "b", "a", "b")
