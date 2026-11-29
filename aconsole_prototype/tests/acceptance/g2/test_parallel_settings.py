from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from infrastructure.persistence.migrations.settings import upgrade


def test_parallel_upgrades_keep_sqlcipher_connections_on_their_thread(tmp_path: Path) -> None:
    start = Barrier(2)

    def migrate(path: Path) -> None:
        _ = start.wait(5)
        upgrade(path, "contract-test-passphrase")

    with ThreadPoolExecutor(2) as executor:
        first = executor.submit(migrate, tmp_path / "first.db")
        second = executor.submit(migrate, tmp_path / "second.db")
        first.result(timeout=10)
        second.result(timeout=10)
    assert (tmp_path / "first.db").stat().st_size > 0
    assert (tmp_path / "second.db").stat().st_size > 0
