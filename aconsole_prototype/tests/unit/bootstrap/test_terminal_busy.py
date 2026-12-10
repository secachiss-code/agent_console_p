"""A running CLI is busy while it keeps drawing on its own, not while it echoes input."""

import time
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest

from bootstrap.browser_terminal_entry import BrowserTerminal
from infrastructure.pty.pty_session import PtySession


def _terminal() -> BrowserTerminal:
    session = cast(PtySession, cast(object, SimpleNamespace(master_fd=3, child=None)))
    return BrowserTerminal("p", "claude", uuid4(), session, None)


def test_spinner_output_marks_busy_and_silence_marks_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    terminal = _terminal()
    assert not terminal.busy
    terminal.mark_output()
    assert terminal.busy
    now[0] += 5.0
    assert not terminal.busy


def test_echo_of_typed_input_is_not_work(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    terminal = _terminal()
    terminal.mark_input()
    now[0] += 0.1
    terminal.mark_output()
    assert not terminal.busy
