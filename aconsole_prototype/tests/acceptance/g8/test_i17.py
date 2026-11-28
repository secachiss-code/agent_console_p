"""I17: parse an allowlisted project CI profile into argv vectors."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.quality.ci_profile import (
    MALFORMED_KIND,
    MISSING_EXECUTABLE_KIND,
    PROGRAM_DENIED_KIND,
    SANDBOX_UNDECLARED_KIND,
    SHELL_COMMAND_KIND,
    UNSUPPORTED_VERSION_KIND,
    CiProfile,
    CiProfileParser,
)

_PARSER = Path(__file__).parents[3] / "src" / "infrastructure" / "quality" / "ci_profile.py"

_LINT = """\
[ci]
version = 1
fail_fast = false

[[ci.stages]]
name = "lint"
stack = "python"
argv = ["ruff", "check", "src"]
sandbox = "bwrap_ro"
"""

_STRING_ARGV = """\
[ci]
version = 1
fail_fast = false

[[ci.stages]]
name = "lint"
stack = "python"
argv = "ruff check src"
sandbox = "bwrap_ro"
"""

_EMPTY_ARGV = """\
[ci]
version = 1
fail_fast = false

[[ci.stages]]
name = "lint"
stack = "python"
argv = []
sandbox = "bwrap_ro"
"""

_FOREIGN_PROGRAM = """\
[ci]
version = 1
fail_fast = false

[[ci.stages]]
name = "lint"
stack = "python"
argv = ["basedpyright", "--outputjson", "src"]
sandbox = "bwrap_ro"
"""

_UNDECLARED_SANDBOX = """\
[ci]
version = 1
fail_fast = false

[[ci.stages]]
name = "lint"
stack = "python"
argv = ["ruff", "check", "src"]
sandbox = "host"
"""

_BAD_VERSION = """\
[ci]
version = 2
fail_fast = false

[[ci.stages]]
name = "lint"
stack = "python"
argv = ["ruff", "check", "src"]
sandbox = "bwrap_ro"
"""

_BROKEN = "[\n"


@dataclass(frozen=True, slots=True)
class _Policy:
    programs: frozenset[str] = frozenset({"ruff"})
    sandboxes: frozenset[str] = frozenset({"bwrap_ro"})

    def allowed_programs(self) -> Collection[str]:
        return self.programs

    def allowed_sandboxes(self) -> Collection[str]:
        return self.sandboxes


class _Runner:
    def __init__(self) -> None:
        self.calls: int = 0

    def run(self, profile: CiProfile) -> None:
        self.calls += 1
        _ = profile


def _handoff(manifest: str, runner: _Runner) -> CiProfile:
    profile = CiProfileParser.parse(manifest, _Policy())
    runner.run(profile)
    return profile


def test_lint_stage_keeps_exact_argv_and_sandbox() -> None:
    profile = CiProfileParser.parse(_LINT, _Policy())
    assert len(profile.stages) == 1
    stage = profile.stages[0]
    assert stage.name == "lint"
    assert stage.argv == ("ruff", "check", "src")
    assert stage.sandbox == "bwrap_ro"
    assert profile.version == 1
    assert profile.fail_fast is False


@pytest.mark.parametrize(
    ("manifest", "kind", "code", "category"),
    [
        pytest.param(
            _STRING_ARGV,
            SHELL_COMMAND_KIND,
            ErrorCode.INVALID_PARAMS,
            ErrorCategory.VALIDATION,
            id="shell-command",
        ),
        pytest.param(
            _EMPTY_ARGV,
            MISSING_EXECUTABLE_KIND,
            ErrorCode.INVALID_PARAMS,
            ErrorCategory.VALIDATION,
            id="empty-argv",
        ),
        pytest.param(
            _FOREIGN_PROGRAM,
            PROGRAM_DENIED_KIND,
            ErrorCode.POLICY_UNSUPPORTED,
            ErrorCategory.SECURITY,
            id="program-outside-policy",
        ),
        pytest.param(
            _UNDECLARED_SANDBOX,
            SANDBOX_UNDECLARED_KIND,
            ErrorCode.POLICY_UNSUPPORTED,
            ErrorCategory.SECURITY,
            id="undeclared-sandbox",
        ),
        pytest.param(
            _BAD_VERSION,
            UNSUPPORTED_VERSION_KIND,
            ErrorCode.INVALID_PARAMS,
            ErrorCategory.VALIDATION,
            id="unsupported-version",
        ),
        pytest.param(
            _BROKEN,
            MALFORMED_KIND,
            ErrorCode.PARSE_ERROR,
            ErrorCategory.VALIDATION,
            id="malformed-toml",
        ),
    ],
)
def test_rejected_manifest_never_reaches_the_runner(
    manifest: str,
    kind: str,
    code: ErrorCode,
    category: ErrorCategory,
) -> None:
    runner = _Runner()
    with pytest.raises(AconsoleError) as caught:
        _ = _handoff(manifest, runner)
    error = caught.value
    assert error.code == code
    assert error.category == category
    assert error.details["kind"] == kind
    assert runner.calls == 0


def test_parser_does_not_start_a_process() -> None:
    text = _PARSER.read_text(encoding="utf-8")
    assert "subprocess" not in text
    assert "os.system" not in text
    assert "create_subprocess" not in text
    assert "shell=True" not in text
    assert "shlex" not in text
