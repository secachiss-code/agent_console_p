from __future__ import annotations

import pytest

from domain.analysis.code_facts_dto import RoleHints
from domain.analysis.file_roles import classify_role


@pytest.mark.parametrize(("path", "role"), [
    ("src/index/reader.py", "source"),
    ("src/index/test_reader.py", "test"),
    ("pkg/reader_test.py", "test"),
    ("client/src/view.test.ts", "test"),
    ("client/src/view.spec.tsx", "test"),
    ("client/tests/e2e/app.e2e.ts", "test"),
    ("web/__tests__/view.ts", "test"),
    ("tests/fixtures/data.json", "test"),
    ("conftest.py", "test"),
    (".github/workflows/ci.yml", "ci"),
    (".gitlab-ci.yml", "ci"),
    ("scripts/ci.sh", "ci"),
    ("Dockerfile", "ci"),
    ("README.md", "docs"),
    ("docs/guide/setup.py", "docs"),
    ("pyproject.toml", "config"),
    ("package-lock.json", "dependency"),
    ("vendor/lib/a.py", "dependency"),
    ("client/src/contracts/generated/api.ts", "generated"),
    ("types/global.d.ts", "generated"),
    ("client/src/ui/glass.css", "source"),
])
def test_conventions(path: str, role: str) -> None:
    assert classify_role(path).value == role


def test_override_and_tool_come_first() -> None:
    hints = RoleHints(overrides=(("src/", "other"), ("src/keep.py", "source")),
                      test_roots=("checks",))
    assert classify_role("src/test_a.py", hints).value == "other"
    assert classify_role("src/keep.py", hints).source == "override"
    found = classify_role("checks/smoke.py", hints)
    assert (found.value, found.source, found.detail) == ("test", "tool", "testpaths: checks")
    assert classify_role("lib/smoke.py", hints).value == "source"
