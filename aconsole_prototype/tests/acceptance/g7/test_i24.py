"""I24: read a bounded line range only inside the confirmed scope."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from application.use_cases.read_scoped_code import (
    CodeSlice,
    ReadScopedCode,
    read,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.index.scoped_file_reader import ScopedFileReader

PROJECT = "prj_i24"
MODULE = "src/pkg/module.py"
MODULE_LINES = (
    "def alpha():\n",
    '    return "one"\n',
    "\n",
    "def beta():\n",
    '    return "two"\n',
    "# tail",
)
MODULE_SOURCE = "".join(MODULE_LINES)
UNICODE_SOURCE = "первая строка\n😀😀😀\nпривет\n"
EMOJI_LINE = "😀😀😀\n"


@dataclass(frozen=True, slots=True)
class _Principal:
    root: str
    project_id: str = PROJECT
    scope: tuple[str, ...] = ("src",)
    project_ids: frozenset[str] | None = None


class _SpyReader:
    """Delegate to the real scoped opener and record every attempted read."""

    def __init__(self, inner: ScopedFileReader) -> None:
        self._inner: ScopedFileReader = inner
        self.calls: list[tuple[str, int, int, int]] = []

    def read_lines(
        self,
        canonical_path: str,
        first_line: int,
        last_line: int,
        byte_cap: int,
    ) -> CodeSlice:
        self.calls.append((canonical_path, first_line, last_line, byte_cap))
        return self._inner.read_lines(canonical_path, first_line, last_line, byte_cap)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "docs").mkdir()
    _ = (root / MODULE).write_text(MODULE_SOURCE, encoding="utf-8")
    _ = (root / "src/pkg/unicode.py").write_text(UNICODE_SOURCE, encoding="utf-8")
    long_line = "x" * 9000 + "\n"
    _ = (root / "src/pkg/long.py").write_text(f"skip\n{long_line}selected\n", encoding="utf-8")
    _ = (root / "docs" / "notes.md").write_text("not source\n", encoding="utf-8")
    return root


def _principal(root: Path, **overrides: object) -> _Principal:
    values: dict[str, object] = {"root": str(root)}
    values.update(overrides)
    return _Principal(**values)  # pyright: ignore[reportArgumentType]


def _use_case(root: Path) -> tuple[ReadScopedCode, _SpyReader]:
    spy = _SpyReader(ScopedFileReader(str(root)))
    return ReadScopedCode(spy), spy


def test_reads_the_exact_one_based_inclusive_range_reproducibly(tree: Path) -> None:
    use_case, _ = _use_case(tree)
    principal = _principal(tree)

    first = use_case.read(principal, MODULE, 2, 4, 4096)
    second = use_case.read(principal, MODULE, 2, 4, 4096)

    assert first == second
    assert first.path == MODULE
    assert (first.first_line, first.last_line) == (2, 4)
    assert first.text == "".join(MODULE_LINES[1:4])
    assert first.byte_count == len(first.text.encode("utf-8"))
    assert first.truncated is False
    assert first.lines == ('    return "one"', "", "def beta():")


def test_the_last_line_is_clamped_to_the_file(tree: Path) -> None:
    use_case, _ = _use_case(tree)

    slice_ = use_case.read(_principal(tree), MODULE, 5, 99, 4096)

    assert slice_.last_line == len(MODULE_LINES)
    assert slice_.text == "".join(MODULE_LINES[4:])
    assert slice_.truncated is False


def test_module_level_read_uses_the_same_scope_contract(tree: Path) -> None:
    principal = _principal(tree)
    reader = ScopedFileReader(str(tree))

    slice_ = read(principal, MODULE, 1, 2, 4096, reader=reader)

    assert slice_.text == "".join(MODULE_LINES[:2])
    assert slice_.path == MODULE


@pytest.mark.parametrize(
    "path",
    [
        "docs/notes.md",
        "../outside.py",
        "src/../../outside.py",
        "/etc/passwd",
        "~/secret.py",
        "src\\pkg\\module.py",
    ],
)
def test_out_of_scope_or_non_canonical_paths_are_refused_before_read(
    tree: Path,
    path: str,
) -> None:
    use_case, spy = _use_case(tree)

    with pytest.raises(AconsoleError) as rejected:
        _ = use_case.read(_principal(tree), path, 1, 1, 128)

    assert rejected.value.code == ErrorCode.SCOPE_VIOLATION
    assert spy.calls == []


def test_a_nul_path_is_refused_before_read(tree: Path) -> None:
    use_case, spy = _use_case(tree)

    with pytest.raises(AconsoleError) as rejected:
        _ = use_case.read(_principal(tree), "src/bad\x00.py", 1, 1, 128)

    assert rejected.value.code == ErrorCode.INVALID_PARAMS
    assert rejected.value.details.get("check") == "path"
    assert spy.calls == []


def test_an_empty_declared_scope_admits_nothing(tree: Path) -> None:
    use_case, spy = _use_case(tree)

    with pytest.raises(AconsoleError) as rejected:
        _ = use_case.read(_principal(tree, scope=()), MODULE, 1, 1, 128)

    assert rejected.value.code == ErrorCode.SCOPE_VIOLATION
    assert rejected.value.category == ErrorCategory.DOMAIN
    assert spy.calls == []


@pytest.mark.thread_unsafe
def test_a_symlink_to_a_file_outside_the_root_is_refused_before_read(
    tmp_path: Path,
    tree: Path,
) -> None:
    outside = tmp_path / "outside.py"
    _ = outside.write_text("secret\n", encoding="utf-8")
    (tree / "src" / "escape.py").symlink_to(outside)
    use_case, spy = _use_case(tree)

    with pytest.raises(AconsoleError) as rejected:
        _ = use_case.read(_principal(tree), "src/escape.py", 1, 1, 128)

    assert rejected.value.code == ErrorCode.SCOPE_VIOLATION
    assert rejected.value.category == ErrorCategory.SECURITY
    assert spy.calls == []


@pytest.mark.thread_unsafe
def test_a_symlinked_directory_outside_the_root_is_refused_before_read(
    tmp_path: Path,
    tree: Path,
) -> None:
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    _ = (outside_dir / "secret.py").write_text("secret\n", encoding="utf-8")
    (tree / "src" / "out").symlink_to(outside_dir, target_is_directory=True)
    use_case, spy = _use_case(tree)

    with pytest.raises(AconsoleError) as rejected:
        _ = use_case.read(_principal(tree), "src/out/secret.py", 1, 1, 128)

    assert rejected.value.code == ErrorCode.SCOPE_VIOLATION
    assert rejected.value.category == ErrorCategory.SECURITY
    assert spy.calls == []


@pytest.mark.thread_unsafe
def test_a_symlink_inside_the_root_but_outside_the_scope_is_refused(
    tree: Path,
) -> None:
    (tree / "src" / "notes_link.py").symlink_to(tree / "docs" / "notes.md")
    use_case, spy = _use_case(tree)

    with pytest.raises(AconsoleError) as rejected:
        _ = use_case.read(_principal(tree), "src/notes_link.py", 1, 1, 128)

    assert rejected.value.code == ErrorCode.SCOPE_VIOLATION
    assert rejected.value.category == ErrorCategory.DOMAIN
    assert spy.calls == []


@pytest.mark.parametrize(
    ("cap", "expected"),
    [
        (3, ""),
        (4, "😀"),
        (7, "😀"),
        (8, "😀😀"),
        (12, "😀😀😀"),
        (13, "😀😀😀\n"),
    ],
)
def test_the_byte_cap_never_splits_a_multibyte_character(
    tree: Path,
    cap: int,
    expected: str,
) -> None:
    path = "src/pkg/unicode.py"
    use_case, _ = _use_case(tree)

    slice_ = use_case.read(_principal(tree), path, 2, 2, cap)

    assert slice_.text == expected
    assert slice_.byte_count == len(slice_.text.encode("utf-8"))
    assert slice_.byte_count <= cap
    assert slice_.truncated is (slice_.text != EMOJI_LINE)
    assert "\ufffd" not in slice_.text
    assert slice_.text.encode("utf-8").decode("utf-8") == expected


def test_a_cyrillic_cap_stops_before_an_incomplete_code_point(tree: Path) -> None:
    path = "src/pkg/unicode.py"
    use_case, _ = _use_case(tree)

    slice_ = use_case.read(_principal(tree), path, 3, 3, 7)

    assert slice_.text == "при"
    assert slice_.byte_count == 6
    assert slice_.truncated is True


def test_chunk_boundaries_do_not_change_line_selection_or_the_cap(tree: Path) -> None:
    path = "src/pkg/long.py"
    use_case, _ = _use_case(tree)

    after_long_line = use_case.read(_principal(tree), path, 3, 3, 64)
    capped_long_line = use_case.read(_principal(tree), path, 2, 2, 100)

    assert after_long_line.text == "selected\n"
    assert after_long_line.last_line == 3
    assert after_long_line.truncated is False
    assert capped_long_line.text == "x" * 100
    assert capped_long_line.byte_count == 100
    assert capped_long_line.truncated is True


@pytest.mark.parametrize(
    ("first_line", "last_line", "byte_cap", "field"),
    [
        (0, 1, 128, "first_line"),
        (2, 1, 128, "last_line"),
        (1, 1, 0, "byte_cap"),
        (True, 1, 128, "first_line"),
        (1, False, 128, "last_line"),
        (1, 1, "128", "byte_cap"),
    ],
)
def test_invalid_ranges_are_refused_before_read(
    tree: Path,
    first_line: object,
    last_line: object,
    byte_cap: object,
    field: str,
) -> None:
    use_case, spy = _use_case(tree)

    with pytest.raises(AconsoleError) as rejected:
        _ = use_case.read(
            _principal(tree),
            MODULE,
            first_line,  # pyright: ignore[reportArgumentType]
            last_line,  # pyright: ignore[reportArgumentType]
            byte_cap,  # pyright: ignore[reportArgumentType]
        )

    assert rejected.value.code == ErrorCode.INVALID_PARAMS
    assert rejected.value.details.get("check") == field
    assert spy.calls == []


def test_a_foreign_project_is_refused_before_read(tree: Path) -> None:
    use_case, spy = _use_case(tree)
    principal = _principal(tree, project_ids=frozenset({"another-project"}))

    with pytest.raises(AconsoleError) as rejected:
        _ = use_case.read(principal, MODULE, 1, 1, 128)

    assert rejected.value.code == ErrorCode.INGEST_UNAUTHORIZED
    assert rejected.value.category == ErrorCategory.SECURITY
    assert spy.calls == []


def test_a_missing_file_is_a_typed_infra_error(tree: Path) -> None:
    use_case, _ = _use_case(tree)

    with pytest.raises(AconsoleError) as rejected:
        _ = use_case.read(_principal(tree), "src/pkg/missing.py", 1, 1, 128)

    assert rejected.value.code == ErrorCode.CODEGRAPH_PARSE_ERROR
    assert rejected.value.category == ErrorCategory.INFRA
    assert rejected.value.details.get("kind") == "code_slice_read_error"
