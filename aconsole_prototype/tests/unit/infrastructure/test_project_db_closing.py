"""The database of a project stays taken until its writer thread has ended."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from infrastructure.persistence.project_db_registry import ProjectDbRegistry

pytestmark = pytest.mark.thread_unsafe


def test_slow_write_keeps_the_database_until_it_is_done(tmp_path: Path) -> None:
    entered, go = threading.Event(), threading.Event()

    def slow(connection: sqlite3.Connection) -> None:
        entered.set()
        assert go.wait(20)
        _ = connection.execute("CREATE TABLE accepted_write (value INTEGER)")

    def quick(connection: sqlite3.Connection) -> None:
        _ = connection.execute("INSERT INTO accepted_write VALUES (7)")

    async def scenario() -> None:
        registry = ProjectDbRegistry(
            lambda project: tmp_path / project / "state.db", tmp_path / "run", close_timeout=0.2)
        (tmp_path / "one").mkdir()
        (tmp_path / "two").mkdir()
        old = await registry.open("one")
        writes = [asyncio.ensure_future(old.writer.submit(slow)),
                  asyncio.ensure_future(old.writer.submit(quick))]
        assert await asyncio.to_thread(entered.wait, 5)

        with pytest.raises(TimeoutError, match="draining"):
            await registry.close("one")
        assert old.writer.depth == 2 and "slow" in old.writer.running
        with pytest.raises(TimeoutError):
            await registry.close("one")
        waiting = asyncio.create_task(registry.close("one"))
        await asyncio.sleep(0.05)
        _ = waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        with pytest.raises(AconsoleError) as refused:
            _ = await registry.open("one")
        assert refused.value.code is ErrorCode.SERVER_BUSY and refused.value.retryable
        assert registry.draining("one") is old.writer
        _ = await registry.open("two")  # Another project does not wait.
        await registry.close("two")

        go.set()
        _ = await asyncio.gather(*writes)
        await registry.close("one")
        assert not old.writer.alive and registry.draining("one") is None
        fresh = await registry.open("one")
        assert fresh.writer is not old.writer
        with fresh.reads.connection() as connection:
            assert connection.execute("SELECT value FROM accepted_write").fetchall() == [(7,)]
        await registry.close("one")

    asyncio.run(scenario())
