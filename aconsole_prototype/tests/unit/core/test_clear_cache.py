from __future__ import annotations

from pathlib import Path

from clear_cache import clear_cache, find_cache


def test_find_cache_skips_venv_and_databases(tmp_path: Path) -> None:
    cache = tmp_path / ".pytest_cache" / "v"
    cache.mkdir(parents=True)
    pyc = tmp_path / "src" / "__pycache__"
    pyc.mkdir(parents=True)
    _ = (pyc / "mod.pyc").write_bytes(b"pyc")
    venv_pyc = tmp_path / ".venv" / "__pycache__"
    venv_pyc.mkdir(parents=True)
    _ = (venv_pyc / "skip.pyc").write_bytes(b"pyc")
    (tmp_path / "data").mkdir()
    _ = (tmp_path / "data" / "settings.db").write_bytes(b"db")
    vite = tmp_path / "node_modules" / ".vite" / "deps"
    vite.mkdir(parents=True)

    found = set(find_cache(tmp_path))

    assert tmp_path / ".pytest_cache" in found
    assert pyc in found
    assert tmp_path / "node_modules" / ".vite" in found
    assert venv_pyc not in found
    assert tmp_path / "data" / "settings.db" not in found


def test_clear_cache_removes_only_cache(tmp_path: Path) -> None:
    (tmp_path / ".ruff_cache").mkdir()
    (tmp_path / "data").mkdir()
    _ = (tmp_path / "data" / "settings.db").write_bytes(b"db")

    removed = clear_cache(tmp_path)

    assert removed == (tmp_path / ".ruff_cache",)
    assert not (tmp_path / ".ruff_cache").exists()
    assert (tmp_path / "data" / "settings.db").is_file()
    assert find_cache(tmp_path) == ()
