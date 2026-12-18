"""0.2.27: spaces, lifetime, LRU eviction and counters of the project cache (D14)."""

from __future__ import annotations

import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from infrastructure.persistence.cache_db import MAX_VALUE_BYTES, CacheDb, open_cache

pytestmark = pytest.mark.thread_unsafe


@pytest.fixture
def cache() -> Iterator[CacheDb]:
    shm = Path("/dev/shm")
    if not shm.is_dir():
        pytest.skip("requires /dev/shm")
    with tempfile.TemporaryDirectory(dir=shm) as directory:
        path = Path(directory)
        path.chmod(0o700)
        opened = open_cache(path)
        if not opened.available:
            pytest.skip("no private tmpfs")
        try:
            yield opened
        finally:
            opened.close()


def test_store_fetch_spaces_and_counters(cache: CacheDb) -> None:
    assert cache.store("answer", "k", b"one")
    assert cache.store("snapshot", "k", b"two")
    assert (cache.fetch("answer", "k"), cache.fetch("snapshot", "k")) == (b"one", b"two")
    assert cache.fetch("answer", "missing") is None
    assert not cache.store("answer", "big", b"x" * (MAX_VALUE_BYTES + 1))
    stats = cache.stats()
    assert (stats["hits"], stats["misses"], stats["rejected"], stats["entries"]) == (2, 1, 1, 2)
    # The old table of markers is untouched by the new one and cleared with it.
    assert cache.put("marker", b"1")
    assert cache.clear() == 3
    assert cache.get("marker") is None and cache.fetch("answer", "k") is None


def test_expired_values_are_misses(cache: CacheDb) -> None:
    assert cache.store("answer", "short", b"v", ttl_s=1)
    assert cache.store("answer", "forever", b"v", ttl_s=0)
    time.sleep(1.1)
    assert cache.fetch("answer", "short") is None
    assert cache.fetch("answer", "forever") == b"v"
    assert cache.stats()["expired"] == 1


def test_a_full_cache_evicts_the_least_recently_used(cache: CacheDb) -> None:
    limit = cache.configure(1 << 20, 1800)
    assert limit == 1 << 20
    value = b"x" * (200 * 1024)
    for index in range(12):
        assert cache.store("snapshot", f"v{index}", value), index
        if index == 0:
            continue
        # The first value stays in use, so the others go before it.
        assert cache.fetch("snapshot", "v0") == value
    stats = cache.stats()
    assert isinstance(stats["evictions"], int)
    assert stats["evictions"] > 0
    assert cache.fetch("snapshot", "v11") == value
    assert int(str(stats["bytes"])) <= 1 << 20


def test_a_value_too_large_forgets_the_older_one(cache: CacheDb) -> None:
    assert cache.store("answer", "k", b"old")
    assert not cache.store("answer", "k", b"x" * (MAX_VALUE_BYTES + 1))
    assert cache.fetch("answer", "k") is None


def test_a_smaller_limit_keeps_the_most_recent_values(cache: CacheDb) -> None:
    value = b"y" * (200 * 1024)
    for index in range(40):
        assert cache.store("snapshot", f"v{index}", value), index
    limit = cache.configure(4 << 20, 1800)
    stats = cache.stats()
    assert limit == 4 << 20
    assert 0 < int(str(stats["entries"])) < 40
    assert cache.fetch("snapshot", "v39") == value
    assert cache.fetch("snapshot", "v0") is None
