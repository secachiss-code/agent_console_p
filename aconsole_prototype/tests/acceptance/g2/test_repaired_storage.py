import sqlite3
import tempfile
from pathlib import Path

import pytest

from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence.cache_db import open_cache
from infrastructure.persistence.project_connection import open_project_reader, open_project_writer
from infrastructure.persistence.settings_key import load_settings_key


def test_settings_uses_keyring_coordinates_and_rejects_missing_key() -> None:
    def get(service: str, account: str) -> str:
        assert (service, account) == ("aconsole", "settings-db")
        return "fixture-key"

    assert load_settings_key(get) == "fixture-key"
    with pytest.raises(AconsoleError):
        _ = load_settings_key(lambda _service, _account: None)


def test_project_reader_refuses_writes(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    writer = open_project_writer(path)
    try:
        writer.execute("CREATE TABLE probe (value INTEGER)").close()
        writer.execute("INSERT INTO probe VALUES (7)").close()
        reader = open_project_reader(path)
        try:
            assert reader.execute("SELECT value FROM probe").fetchall() == [(7,)]
            with pytest.raises(sqlite3.OperationalError):
                reader.execute("INSERT INTO probe VALUES (8)").close()
        finally:
            reader.close()
    finally:
        writer.close()


def test_cache_round_trips_on_tmpfs_and_removes_its_files() -> None:
    shm = Path("/dev", "shm")
    if not shm.is_dir():
        pytest.skip("requires /dev/shm")
    with tempfile.TemporaryDirectory(dir=shm) as directory:
        path = Path(directory)
        cache = open_cache(path)
        try:
            assert cache.get("key") is None
            assert cache.put("key", b"payload")
            assert cache.get("key") == b"payload"
        finally:
            cache.close()
        assert list(path.iterdir()) == []
