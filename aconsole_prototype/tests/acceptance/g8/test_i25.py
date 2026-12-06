"""I25: replace a vault note only when the expected bytes are still current.

The fixture keeps one note with CRLF line endings. An identical export must not
touch the file, so its mtime and bytes stay exactly as they were. A real export
writes a unique sibling temporary file and atomically replaces the target.

The conflict boundary injects an external edit after the writer has read the
note and created its temporary file. The last compare before the rename must
reject the stale replacement, keep the user's bytes, and remove the temporary
file. A same-bytes inode swap is also rejected because identity, not only the
digest, participates in that compare.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import infrastructure.vault.vault_writer as vault_writer
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from infrastructure.vault.vault_reconciler import ContentDigest
from infrastructure.vault.vault_writer import (
    WriteKind,
    WriteOutcome,
    replace_from_unique_sibling,
    replace_note,
    replace_note_or_raise,
)

_BASE = (
    b"---\r\n"
    b"slug: index-strategy\r\n"
    b"revision: 2\r\n"
    b"status: in_progress\r\n"
    b"---\r\n"
    b"\r\n"
    b"## User notes\r\n"
    b"Keep this paragraph unchanged.\r\n"
    b"\r\n"
    b"<!-- aconsole:managed:start -->\r\n"
    b"Revision 2. Linked node a.\r\n"
    b"<!-- aconsole:managed:end -->\r\n"
)
_REPLACEMENT = _BASE.replace(
    b"Revision 2. Linked node a.\r\n",
    b"Revision 3. Linked node a and b.\r\n",
)
_EXTERNAL = _BASE.replace(
    b"Keep this paragraph unchanged.\r\n",
    b"Keep this paragraph unchanged.\r\nA user paragraph written outside.\r\n",
)
_OLD_MTIME_NS = 1_600_000_000_123_456_789


def _temps(path: Path) -> list[Path]:
    return [
        entry
        for entry in path.parent.iterdir()
        if entry.name.startswith(f".{path.name}.") and entry.name.endswith(".aconsole.tmp")
    ]


def _write_note(path: Path, payload: bytes = _BASE) -> None:
    _ = path.write_bytes(payload)
    os.utime(path, ns=(_OLD_MTIME_NS, _OLD_MTIME_NS))


def test_identical_export_is_a_noop_that_preserves_bytes_and_mtime(tmp_path: Path) -> None:
    path = tmp_path / "index-strategy.md"
    _write_note(path)
    before = path.stat()

    outcome = replace_note(path, ContentDigest.of(_BASE), _BASE)

    assert isinstance(outcome, WriteOutcome)
    assert outcome.kind is WriteKind.UNCHANGED
    assert outcome.status is WriteKind.UNCHANGED
    assert outcome.unchanged is True
    assert outcome.noop is True
    assert outcome.changed is False
    assert outcome.conflict is False
    assert outcome.error is None
    assert outcome.content == _BASE
    assert outcome.bytes == _BASE
    assert outcome.text == _BASE.decode("utf-8")
    assert outcome.expected == ContentDigest.of(_BASE)
    assert outcome.actual == ContentDigest.of(_BASE)
    assert outcome.digest == ContentDigest.of(_BASE)
    assert outcome.previous_mtime_ns == _OLD_MTIME_NS
    assert outcome.mtime_ns == _OLD_MTIME_NS

    after = path.stat()
    assert path.read_bytes() == _BASE
    assert b"\r\n" in path.read_bytes()
    assert after.st_mtime_ns == before.st_mtime_ns == _OLD_MTIME_NS
    assert after.st_ino == before.st_ino
    assert _temps(path) == []


def test_replacement_is_atomic_and_a_repeated_identical_export_keeps_mtime(
    tmp_path: Path,
) -> None:
    path = tmp_path / "index-strategy.md"
    _write_note(path)

    replaced = replace_note(path, ContentDigest.of(_BASE), _REPLACEMENT)

    assert replaced.kind is WriteKind.REPLACED
    assert replaced.replaced is True
    assert replaced.written is True
    assert replaced.changed is True
    assert replaced.error is None
    assert replaced.actual == ContentDigest.of(_REPLACEMENT)
    assert replaced.content == _REPLACEMENT
    assert path.read_bytes() == _REPLACEMENT
    assert b"\r\n" in path.read_bytes()
    assert _temps(path) == []

    replaced_mtime = path.stat().st_mtime_ns
    repeated = replace_note(path, ContentDigest.of(_REPLACEMENT), _REPLACEMENT)

    assert repeated.kind is WriteKind.UNCHANGED
    assert repeated.previous_mtime_ns == replaced_mtime
    assert repeated.mtime_ns == replaced_mtime
    assert path.stat().st_mtime_ns == replaced_mtime
    assert path.read_bytes() == _REPLACEMENT
    assert _temps(path) == []


def test_conflicting_export_keeps_external_text_and_removes_no_temp(tmp_path: Path) -> None:
    path = tmp_path / "index-strategy.md"
    _write_note(path, _EXTERNAL)

    outcome = replace_note(path, ContentDigest.of(_BASE), _REPLACEMENT)

    assert outcome.kind is WriteKind.CONFLICT
    assert outcome.conflict is True
    assert outcome.is_conflict is True
    assert outcome.changed is False
    assert outcome.error is not None
    assert outcome.code is ErrorCode.VAULT_SYNC_CONFLICT
    assert outcome.error.code is ErrorCode.VAULT_SYNC_CONFLICT
    assert outcome.expected == ContentDigest.of(_BASE)
    assert outcome.actual == ContentDigest.of(_EXTERNAL)
    assert outcome.content == _EXTERNAL
    assert outcome.external_content == _EXTERNAL
    assert b"A user paragraph written outside." in outcome.content
    assert outcome.error.details["check"] == "digest"
    assert outcome.error.details["actual_digest"] == ContentDigest.of(_EXTERNAL).value

    assert path.read_bytes() == _EXTERNAL
    assert _temps(path) == []


def test_external_edit_after_read_is_rejected_by_the_last_compare(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "index-strategy.md"
    _write_note(path)
    original = vault_writer._write_temp_sibling  # pyright: ignore[reportPrivateUsage]

    def _write_then_edit(target: Path, payload: bytes, mode: int) -> Path:
        temp = original(target, payload, mode)
        _ = target.write_bytes(_EXTERNAL)
        return temp

    monkeypatch.setattr(
        vault_writer,
        "_write_temp_sibling",
        _write_then_edit,
    )

    outcome = replace_note(path, ContentDigest.of(_BASE), _REPLACEMENT)

    assert outcome.kind is WriteKind.CONFLICT
    assert outcome.error is not None
    assert outcome.error.code is ErrorCode.VAULT_SYNC_CONFLICT
    assert outcome.error.details["check"] == "digest"
    assert outcome.content == _EXTERNAL
    assert path.read_bytes() == _EXTERNAL
    assert b"Revision 3. Linked node a and b." not in path.read_bytes()
    assert _temps(path) == []


def test_same_bytes_but_new_identity_is_a_conflict_and_keeps_user_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "index-strategy.md"
    _write_note(path)
    original = vault_writer._write_temp_sibling  # pyright: ignore[reportPrivateUsage]

    def _write_then_swap(target: Path, payload: bytes, mode: int) -> Path:
        temp = original(target, payload, mode)
        swap = target.with_name(f".{target.name}.swap")
        _ = swap.write_bytes(_BASE)
        os.replace(swap, target)
        return temp

    monkeypatch.setattr(
        vault_writer,
        "_write_temp_sibling",
        _write_then_swap,
    )

    outcome = replace_note(path, ContentDigest.of(_BASE), _REPLACEMENT)

    assert outcome.kind is WriteKind.CONFLICT
    assert outcome.actual == ContentDigest.of(_BASE)
    assert outcome.error is not None
    assert outcome.error.code is ErrorCode.VAULT_SYNC_CONFLICT
    assert outcome.error.details["check"] == "identity"
    assert path.read_bytes() == _BASE
    assert not (tmp_path / f".{path.name}.swap").exists()
    assert _temps(path) == []


def test_strict_form_raises_on_conflict_without_changing_the_note(tmp_path: Path) -> None:
    path = tmp_path / "index-strategy.md"
    _write_note(path, _EXTERNAL)

    with pytest.raises(AconsoleError) as caught:
        _ = replace_note_or_raise(path, ContentDigest.of(_BASE), _REPLACEMENT)

    assert caught.value.code is ErrorCode.VAULT_SYNC_CONFLICT
    assert caught.value.details["path"] == str(path)
    assert path.read_bytes() == _EXTERNAL
    assert _temps(path) == []


def test_replace_failure_still_removes_the_temporary_sibling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "index-strategy.md"
    _write_note(path)

    def _fail_replace(source: Path | str, target: Path | str) -> None:
        _ = (source, target)
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", _fail_replace)

    with pytest.raises(OSError, match="replace failed"):
        _ = replace_note(path, ContentDigest.of(_BASE), _REPLACEMENT)

    assert path.read_bytes() == _BASE
    assert _temps(path) == []


def test_missing_target_is_a_conflict_and_is_not_created(tmp_path: Path) -> None:
    path = tmp_path / "missing.md"

    outcome = replace_note(path, ContentDigest.of(_BASE), _REPLACEMENT)

    assert outcome.kind is WriteKind.CONFLICT
    assert outcome.actual is None
    assert outcome.error is not None
    assert outcome.error.code is ErrorCode.VAULT_SYNC_CONFLICT
    assert outcome.error.details["check"] == "missing"
    assert outcome.content == b""
    assert outcome.mtime_ns is None
    assert not path.exists()
    assert _temps(path) == []


def test_low_level_sibling_replacement_preserves_crlf(tmp_path: Path) -> None:
    path = tmp_path / "index-strategy.md"
    _write_note(path)

    replace_from_unique_sibling(path, _REPLACEMENT)

    assert path.read_bytes() == _REPLACEMENT
    assert b"\r\n" in path.read_bytes()
    assert _temps(path) == []
