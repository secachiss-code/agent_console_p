"""The start compares the make-up of a choice, not only its count, with the preview."""

from __future__ import annotations

from bootstrap.browser_fix_choice import targets_version
from contracts.finding_fix_dto import FixTarget


def _target(path: str, line: int) -> FixTarget:
    return FixTarget(extension_id="ruff", check_id="lint", rule="I001", path=path, line=line,
                     message="m")


def test_the_same_count_with_other_findings_has_another_version() -> None:
    shown = (_target("a.py", 1), _target("b.py", 2))
    assert targets_version(shown) == targets_version((_target("a.py", 1), _target("b.py", 2)))
    assert targets_version(shown) != targets_version((_target("a.py", 1), _target("c.py", 2)))
    assert targets_version(shown) != targets_version((_target("a.py", 1), _target("b.py", 3)))
