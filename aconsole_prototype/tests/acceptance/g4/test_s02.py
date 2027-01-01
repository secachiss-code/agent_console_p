"""S02: admit a live environment only when it stays inside the S01 policy."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest
from tests.acceptance.g4.environment_fixtures import (
    environment_snapshot,
    matching_environment,
    undeclared_home_environment,
)

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.security.fail_closed_inspector import FailClosedInspector

_KIND = "analysis"
_WORKTREE = "/aconsole/fixture/worktree"
_ARTIFICIAL_HOME = "/aconsole/fixture/agent-home"
_SECURITY = Path(__file__).parents[3] / "src" / "infrastructure" / "security"
_CHECKED_SOURCES = (
    _SECURITY / "fail_closed_inspector.py",
    Path(__file__).with_name("environment_fixtures.py"),
)


@dataclass(frozen=True, slots=True)
class _Binding:
    source: str
    destination: str
    access: str


@dataclass(frozen=True, slots=True)
class _Policy:
    access: str

    def allowed_mounts(self, target_kind: str, worktree: str) -> tuple[_Binding, ...]:
        destination = "/work" if target_kind == _KIND else "/src"
        return (_Binding(worktree, destination, self.access),)

    def allowed_env(self, target_kind: str) -> Mapping[str, str]:
        return {"PATH": "/usr/bin", "LANG": "C", "ACONSOLE_TARGET": target_kind}

    def allowed_network(self, target_kind: str) -> bool:
        return target_kind == "agent"


class _Spy:
    def __init__(self) -> None:
        self.count: int = 0

    def __call__(self) -> str:
        self.count += 1
        return "started"


def test_matching_fixture_starts_once_and_extra_home_does_not() -> None:
    policy = _Policy("ro")
    inspector = FailClosedInspector()
    launch = _Spy()
    allowed = matching_environment(policy, target_kind=_KIND, worktree=_WORKTREE)
    started = inspector.start(policy, allowed, launch, target_kind=_KIND, worktree=_WORKTREE)
    assert started == "started"
    assert launch.count == 1

    rejected = undeclared_home_environment(
        policy,
        target_kind=_KIND,
        worktree=_WORKTREE,
        artificial_home=_ARTIFICIAL_HOME,
    )
    with pytest.raises(AconsoleError) as caught:
        _ = inspector.start(policy, rejected, launch, target_kind=_KIND, worktree=_WORKTREE)
    assert caught.value.code == ErrorCode.ISOLATION_VIOLATION
    assert caught.value.category == ErrorCategory.SECURITY
    assert _ARTIFICIAL_HOME in caught.value.message
    assert launch.count == 1


def test_declared_readonly_mount_rejects_rw() -> None:
    policy = _Policy("ro")
    declared = policy.allowed_mounts(_KIND, _WORKTREE)[0]
    actual = environment_snapshot(
        (_Binding(declared.source, declared.destination, "rw"),),
        policy.allowed_env(_KIND),
        policy.allowed_network(_KIND),
    )
    launch = _Spy()
    with pytest.raises(AconsoleError) as caught:
        _ = FailClosedInspector().start(
            policy,
            actual,
            launch,
            target_kind=_KIND,
            worktree=_WORKTREE,
        )
    assert caught.value.code == ErrorCode.ISOLATION_VIOLATION
    assert "(rw)" in caught.value.message
    assert launch.count == 0


def test_stricter_readonly_actual_still_starts() -> None:
    policy = _Policy("rw")
    declared = policy.allowed_mounts(_KIND, _WORKTREE)[0]
    actual = environment_snapshot(
        (_Binding(declared.source, declared.destination, "ro"),),
        policy.allowed_env(_KIND),
        policy.allowed_network(_KIND),
    )
    launch = _Spy()
    assert (
        FailClosedInspector().start(
            policy,
            actual,
            launch,
            target_kind=_KIND,
            worktree=_WORKTREE,
        )
        == "started"
    )
    assert launch.count == 1


def test_unreadable_parameters_do_not_start() -> None:
    policy = _Policy("ro")
    launch = _Spy()
    hidden = environment_snapshot(
        (_Binding("~/hidden", "/work", "ro"),),
        policy.allowed_env(_KIND),
        policy.allowed_network(_KIND),
    )
    missing = environment_snapshot(None, policy.allowed_env(_KIND), False)
    inspector = FailClosedInspector()
    for actual in (hidden, missing):
        with pytest.raises(AconsoleError) as caught:
            _ = inspector.start(policy, actual, launch, target_kind=_KIND, worktree=_WORKTREE)
        assert caught.value.code == ErrorCode.ISOLATION_VIOLATION
    assert launch.count == 0


def test_extra_env_or_network_does_not_start() -> None:
    policy = _Policy("ro")
    base = matching_environment(policy, target_kind=_KIND, worktree=_WORKTREE)
    leaked = dict(base.env or {})
    leaked["LD_PRELOAD"] = "/aconsole/fixture/lib.so"
    launch = _Spy()
    inspector = FailClosedInspector()
    with pytest.raises(AconsoleError) as caught:
        _ = inspector.start(
            policy,
            environment_snapshot(base.mounts, leaked, False),
            launch,
            target_kind=_KIND,
            worktree=_WORKTREE,
        )
    assert caught.value.code == ErrorCode.ISOLATION_VIOLATION
    assert "LD_PRELOAD" in caught.value.message
    with pytest.raises(AconsoleError) as caught:
        _ = inspector.start(
            policy,
            environment_snapshot(base.mounts, base.env, True),
            launch,
            target_kind=_KIND,
            worktree=_WORKTREE,
        )
    assert caught.value.code == ErrorCode.ISOLATION_VIOLATION
    assert launch.count == 0


def test_inspector_does_not_read_the_user_home() -> None:
    text = "\n".join(path.read_text(encoding="utf-8") for path in _CHECKED_SOURCES)
    assert "Path.home" not in text
    assert "expanduser" not in text
    assert 'environ["HOME"]' not in text
    assert 'environ.get("HOME"' not in text
    assert _ARTIFICIAL_HOME != str(Path.home())
    assert not _ARTIFICIAL_HOME.startswith(str(Path.home()))
