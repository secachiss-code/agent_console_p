"""I14: the tree state hash excludes only frozen artifact paths."""

from __future__ import annotations

import hashlib

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.git.state_hash_calculator import (
    STATE_HASH_SCHEMA,
    TREE_HASH_MAGIC,
    ArtifactMatcher,
    TreeEntry,
    hash_state,
    is_declared_artifact,
)

_ARTIFACTS = ArtifactMatcher(("logs/", "reports/PL-2.md"))


def _tree(
    *,
    log_oid: str = "log-v1",
    logs2_oid: str = "logs2-v1",
    src_oid: str = "src-v1",
    src_mode: str = "100644",
    src_kind: str = "blob",
    test_oid: str = "test-v1",
    extra: tuple[TreeEntry, ...] = (),
) -> tuple[TreeEntry, ...]:
    """The PL-2 fixture: sources, a test, a gate config, and a log scope."""
    return (
        TreeEntry("src/plan.py", src_mode, src_oid, src_kind),
        TreeEntry("tests/test_plan.py", "100644", test_oid, "blob"),
        TreeEntry("gate.toml", "100644", "gate-v1", "blob"),
        TreeEntry("logs/a", "100644", log_oid, "blob"),
        TreeEntry("logs2/a", "100644", logs2_oid, "blob"),
        *extra,
    )


def test_logs_artifact_is_ignored_but_src_and_a_sibling_directory_are_not() -> None:
    baseline = hash_state(_tree(), _ARTIFACTS)

    assert hash_state(_tree(log_oid="log-v2"), _ARTIFACTS) == baseline
    assert hash_state(_tree(logs2_oid="logs2-v2"), _ARTIFACTS) != baseline
    assert hash_state(_tree(src_oid="src-v2"), _ARTIFACTS) != baseline


def test_path_mode_and_object_kind_all_participate_in_the_digest() -> None:
    baseline = hash_state(_tree(), _ARTIFACTS)

    assert hash_state(_tree(src_mode="100755"), _ARTIFACTS) != baseline
    assert hash_state(_tree(src_kind="tree"), _ARTIFACTS) != baseline
    assert hash_state(_tree(src_oid="src-v2"), _ARTIFACTS) != baseline


def test_only_the_exact_report_path_is_excluded() -> None:
    baseline = hash_state(_tree(), _ARTIFACTS)
    report = TreeEntry("reports/PL-2.md", "100644", "report-v1", "blob")
    backup = TreeEntry("reports/PL-2.md.bak", "100644", "backup-v1", "blob")

    # A report commit moves HEAD but not the verified tree key.
    with_report = _tree(extra=(report,))
    assert hash_state(with_report, _ARTIFACTS) == baseline

    changed_report = _tree(extra=(TreeEntry("reports/PL-2.md", "100644", "report-v2", "blob"),))
    assert hash_state(changed_report, _ARTIFACTS) == baseline

    # A near-miss path is not the declared artifact.
    with_backup = _tree(extra=(backup,))
    assert hash_state(with_backup, _ARTIFACTS) != baseline

    changed_backup = _tree(extra=(TreeEntry("reports/PL-2.md.bak", "100644", "backup-v2", "blob"),))
    assert hash_state(changed_backup, _ARTIFACTS) != hash_state(with_backup, _ARTIFACTS)

    # Editing a contract test after the report never reuses the old key.
    assert hash_state(_tree(test_oid="test-v2"), _ARTIFACTS) != baseline


def test_component_boundaries_are_not_prefixes_of_other_names() -> None:
    assert is_declared_artifact("logs/a", _ARTIFACTS)
    assert is_declared_artifact("logs/deep/a", _ARTIFACTS)
    assert not is_declared_artifact("logs2/a", _ARTIFACTS)
    assert not is_declared_artifact("src/logs/a", _ARTIFACTS)

    assert is_declared_artifact("reports/PL-2.md", _ARTIFACTS)
    assert not is_declared_artifact("reports/PL-2.md.bak", _ARTIFACTS)
    assert not is_declared_artifact("reports/PL-2.mdx", _ARTIFACTS)

    # The scope spelling without the trailing slash is still a directory.
    assert is_declared_artifact("logs/a", ArtifactMatcher(("logs",)))
    assert not is_declared_artifact("logs2/a", ArtifactMatcher(("logs",)))


def test_two_traversal_orders_produce_the_same_digest() -> None:
    entries = _tree(
        extra=(
            TreeEntry("reports/PL-2.md", "100644", "report-v1", "blob"),
            TreeEntry("src/deep/z.py", "100644", "src-z", "blob"),
        )
    )
    forward = hash_state(entries, _ARTIFACTS)
    reverse = hash_state(tuple(reversed(entries)), _ARTIFACTS)

    assert forward == reverse
    assert hash_state(iter(entries), _ARTIFACTS) == forward


def test_empty_matcher_keeps_the_log_in_the_digest() -> None:
    without_artifacts = ArtifactMatcher()
    assert not without_artifacts
    assert without_artifacts.is_empty
    assert hash_state(_tree(), without_artifacts) == hash_state(_tree(), ())
    assert hash_state(_tree(log_oid="log-v2"), without_artifacts) != hash_state(
        _tree(), without_artifacts
    )


def test_one_shot_artifact_iterable_excludes_every_declared_path() -> None:
    baseline = hash_state(_tree(), _ARTIFACTS)
    extra = (
        TreeEntry("reports/PL-2.md", "100644", "report-v1", "blob"),
        TreeEntry("logs/b", "100644", "log-b", "blob"),
    )
    extended = _tree(extra=extra)
    assert hash_state(extended, _ARTIFACTS) == baseline

    artifacts = ("logs/", "reports/PL-2.md")
    assert hash_state(extended, (path for path in artifacts)) == baseline
    assert hash_state(extended, iter(artifacts)) == baseline
    assert hash_state(extended, list(artifacts)) == baseline


def test_canonical_wire_uses_length_prefixed_path_mode_kind_and_oid() -> None:
    entries = (
        TreeEntry("src/a\nb:c.py", "100644", "oid-a", "blob"),
        TreeEntry("src/ж.py", "100755", "oid-b", "blob"),
    )
    matcher = ArtifactMatcher(("logs/",))

    expected = hashlib.sha256()
    expected.update(TREE_HASH_MAGIC)
    for entry in sorted(entries, key=lambda item: item.path.encode("utf-8")):
        for value in (
            entry.path.encode("utf-8"),
            entry.mode.encode("ascii"),
            entry.kind.encode("ascii"),
            entry.oid.encode("ascii"),
        ):
            expected.update(len(value).to_bytes(4, "big"))
            expected.update(value)

    assert TREE_HASH_MAGIC == f"{STATE_HASH_SCHEMA}\n".encode("ascii")
    assert hash_state(entries, matcher) == expected.hexdigest()


def test_freeze_contracts_can_build_the_matcher() -> None:
    class _Contract:
        artifact_paths: tuple[str, ...] = ("logs/",)

    matcher = ArtifactMatcher.from_freeze((_Contract(),))
    assert matcher.paths == ("logs/",)
    assert hash_state(_tree(log_oid="log-v2"), matcher) == hash_state(_tree(), matcher)


def test_parent_component_is_rejected_before_hashing() -> None:
    with pytest.raises(AconsoleError) as caught:
        _ = ArtifactMatcher(("../logs",))

    error = caught.value
    assert error.code == ErrorCode.SCOPE_VIOLATION
    assert error.category == ErrorCategory.DOMAIN
