from __future__ import annotations

import ast
from pathlib import Path

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.id_generator import IdGenerator
from core.tools.json_serializer import JsonSerializer
from core.tools.path_sanitizer import PathSanitizer

_APP = Path(__file__).resolve().parents[3]


def test_error_string_uses_numeric_code() -> None:
    error = AconsoleError(
        code=ErrorCode.WORKTREE_BUSY,
        category=ErrorCategory.DOMAIN,
        message="busy",
        hint="handoff",
    )
    assert str(error) == "[DOMAIN:2001] busy (Hint: handoff)"


def test_id_prefixes_are_unique_uuid7() -> None:
    minted = {
        "prj": IdGenerator.project_id(),
        "ses": IdGenerator.session_id(),
        "tab": IdGenerator.tab_id(),
        "pln": IdGenerator.plan_id(),
        "nod": IdGenerator.node_id(),
        "att": IdGenerator.attempt_id(),
        "job": IdGenerator.job_id(),
    }
    assert len(set(minted.values())) == len(minted)
    for prefix, value in minted.items():
        assert value.startswith(prefix + "_")
        assert len(value) == len(prefix) + 1 + 32


def test_path_sanitizer_rejects_escape(tmp_path: Path) -> None:
    inside = tmp_path / "work"
    inside.mkdir()
    assert PathSanitizer.within_root(str(inside), "src/main.py") == "src/main.py"
    with pytest.raises(AconsoleError) as caught:
        _ = PathSanitizer.within_root(str(inside), "../outside")
    assert caught.value.code == ErrorCode.SCOPE_VIOLATION


def test_json_roundtrip_is_canonical() -> None:
    encoded = JsonSerializer.dumps({"b": 1, "a": ["x", None]})
    assert encoded == '{"a":["x",null],"b":1}'
    assert JsonSerializer.loads(encoded) == {"a": ["x", None], "b": 1}


def test_json_rejects_trailing_data() -> None:
    with pytest.raises(AconsoleError) as caught:
        _ = JsonSerializer.loads('{"a":1} trailing')
    assert caught.value.code == ErrorCode.INVALID_PARAMS


def test_domain_sources_do_not_import_forbidden_modules() -> None:
    forbidden = {"asyncio", "sqlite3", "subprocess", "msgspec", "gi"}
    domain = _APP / "src" / "domain"
    for path in domain.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = {alias.name.split(".")[0] for alias in node.names}
                assert names.isdisjoint(forbidden)
            if isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden


def test_synthetic_domain_violation_is_reported(tmp_path: Path) -> None:
    sample = tmp_path / "domain" / "leak.py"
    sample.parent.mkdir()
    _ = sample.write_text('def run(cur):\n    cur.execute("SELECT 1")\n', encoding="utf-8")
    from check_no_raw_sql import find_sql

    findings = find_sql(tmp_path)
    assert any("RAW_SQL" in item for item in findings)


def test_granularity_catches_two_public_classes(tmp_path: Path) -> None:
    sample = tmp_path / "pair.py"
    _ = sample.write_text("class Alpha:\n    pass\n\nclass Beta:\n    pass\n", encoding="utf-8")
    from check_granularity import check_file

    findings = check_file(sample, tmp_path)
    assert any("ONE_CLASS_PER_FILE" in item for item in findings)
