"""The cache file could not be made safe; the project runs without a cache."""

from __future__ import annotations


class CacheUnavailable(RuntimeError):
    pass
