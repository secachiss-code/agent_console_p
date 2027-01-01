"""What must not leak: keys in text, data files on disk, permissions of an agent."""

from __future__ import annotations

from pathlib import Path

import pytest

from application.context.secret_rules import hide_secrets
from bootstrap.data_dir_lock import DataDirLock
from infrastructure.agents.opencode_private_server import (
    PERMISSION_OVERLAY,
    STRICT_OVERLAY,
    with_own_settings,
)
from infrastructure.persistence.private_files import private_database

_X = "abcdefghij0123456789"
_SECRETS = [
    ("aws AKIA" + "ABCDEFGHIJKLMNOP", "ABCDEFGHIJKLMNOP"),
    ("AIza" + "SyA1234567890abcdefghijklmnopqrstuv", "SyA1234567890"),
    ("xoxb-" + _X, _X), ("github_pat_" + _X + _X, _X), ("glpat-" + _X, _X),
    ("eyJhbGciOiJI." + "eyJzdWIiOiIx." + "c2lnbmF0dXJl", "c2lnbmF0dXJl"),
    ('"token": "' + _X + '"', _X), (r'{\"token\": \"' + _X + r'\"}', _X),
    ("token: " + _X, _X), ("SECRET_KEY=correcthorse", "correcthorse"),
    ("export DB_PASSWORD='p w d x'", "p w d x"), ("aws_secret_access_key = " + _X, _X),
    ("postgres://user:hunter2@db/x", "hunter2"), ("redis://:hunter2@host", "hunter2"),
    ("curl -H 'Authorization: Bearer " + _X + "'", _X), ("password=hunter", "hunter"),
]


@pytest.mark.parametrize(("text", "secret"), _SECRETS)
def test_secrets_are_hidden(text: str, secret: str) -> None:
    clean, count = hide_secrets(f"before {text} after" if "=" not in text else text, "###")
    assert secret not in clean and count >= 1


@pytest.mark.parametrize("text", [
    "def check(token: str, secret: bytes | None = None) -> None:", "max_tokens = 200000",
    "token = self.tokens[0]", "key_hash = hashlib.sha256(raw).hexdigest()",
    "secret_name = request.secret_name", "http://localhost:8765/path@x", "sk-loading",
    "self._token: str = token_urlsafe(32)", "input_tokens: 12345", "TOKENS = frozenset((1, 2))",
])
def test_ordinary_code_stays_readable(text: str) -> None:
    assert hide_secrets(text, "###") == (text, 0)


def test_data_files_are_closed_to_others(tmp_path: Path) -> None:
    projects = tmp_path / "projects"
    projects.mkdir(mode=0o755)
    database, journal = tmp_path / "settings.db", tmp_path / "settings.db-journal"
    for path in (database, journal):
        path.touch(0o644)
    private_database(database)
    lock = DataDirLock.take(database)
    assert lock is not None
    lock.release()
    assert [path.stat().st_mode & 0o777 for path in (projects, database, journal)] == [
        0o700, 0o600, 0o600]


def test_own_opencode_settings_cannot_switch_the_questions_off() -> None:
    own = """{"model": "a/b", "permission": {"shell": "allow", "webfetch": "deny", "*": "allow"},
              "agent": {"build": {"prompt": "p", "permission": {"edit": "allow"}}}}"""
    merged = with_own_settings(own, {**PERMISSION_OVERLAY, "mcp": {"aconsole": {}}})
    assert merged["model"] == "a/b" and merged["mcp"] == {"aconsole": {}}
    assert merged["permission"] == {**PERMISSION_OVERLAY["permission"], "webfetch": "deny"}
    assert merged["agent"] == {"build": {"prompt": "p", "permission": {}}}
    for broken in ("", "not json", "[1]", '{"permission": "allow"}'):
        assert with_own_settings(broken, STRICT_OVERLAY)["permission"] == STRICT_OVERLAY[
            "permission"]
