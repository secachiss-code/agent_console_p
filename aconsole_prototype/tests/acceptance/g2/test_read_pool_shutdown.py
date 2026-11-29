from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from infrastructure.persistence.sqlite_read_pool import SqliteReadPool


def test_closing_pool_wakes_waiter_before_borrowed_connection_returns(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    sqlite3.connect(path).close()
    pool = SqliteReadPool(
        path, size=1, connect=lambda db: sqlite3.connect(db, check_same_thread=False),
    )
    waiting = threading.Event()
    finished = threading.Event()
    errors: list[Exception] = []
    original_wait = pool._condition.wait  # pyright: ignore[reportPrivateUsage]

    def observed_wait(timeout: float | None = None) -> bool:
        waiting.set()
        return original_wait(timeout)

    pool._condition.wait = observed_wait  # pyright: ignore[reportPrivateUsage]

    def borrow() -> None:
        try:
            with pool.connection():
                raise AssertionError("closed pool granted a connection")
        except RuntimeError as error:
            errors.append(error)
        finally:
            finished.set()

    with pool.connection():
        thread = threading.Thread(target=borrow, daemon=True)
        thread.start()
        assert waiting.wait(2)
        pool.close()
        assert finished.wait(2)
    thread.join(2)
    assert not thread.is_alive()
    assert len(errors) == 1
    assert "closed" in str(errors[0])
